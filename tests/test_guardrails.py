import asyncio
import io
import re

import pytest

from backend.auth.firebase_auth import AuthUser
from backend.database.neo4j_client import db_client
from backend.mcp import server
from backend.orchestration import chat_graph, confirm
from backend.rag import ingest

STUDENT = {"reg_no": "21XX1A0501", "name": "Arjun Rao", "attendance": 78}
UPDATE = ("update_student_data", {"student_identifier": "21XX1A0501", "field": "attendance", "value": "85"})


@pytest.fixture
def say(monkeypatch):
    """Send one message; the fake model calls the given tools. Returns the tool results."""
    saved = []
    confirm._pending.clear()
    monkeypatch.setattr(db_client, "get_student_data", lambda reg_no: dict(STUDENT))
    monkeypatch.setattr(db_client, "update_student_data", lambda reg_no, fields: saved.append((reg_no, fields)) or True)
    monkeypatch.setattr(db_client, "remove_student", lambda reg_no: saved.append(("removed", reg_no)) or True)

    def _say(message, *calls, role="faculty", session="s1", uid="f1"):
        results = []

        async def fake_agent(*, tool_executor, **kwargs):
            for name, args in calls:
                results.append(await tool_executor(name, args))
            return {"answer": "", "tool_used": None, "data": {}}

        monkeypatch.setattr(chat_graph, "run_agent", fake_agent)

        async def run():
            await chat_graph.run_chat_graph(
                original_message=message, query=message, history=[], uid=uid,
                reg_no="21XX1A0501" if role == "student" else None, role=role, session_id=session,
            )
            await asyncio.gather(*server._audit_tasks)

        asyncio.run(run())
        return results

    _say.saved = saved
    return _say


def test_change_waits_for_yes(say):
    first = say("update Arjun's attendance to 85", UPDATE)
    assert "NOT DONE YET" in first[0] and "attendance from 78 to 85" in first[0]
    assert say.saved == []
    say("yes", UPDATE)
    assert say.saved == [("21XX1A0501", {"attendance": 85})]


def test_repeating_the_call_in_one_turn_is_not_confirmation(say):
    say("who knows python?", UPDATE, UPDATE, UPDATE)
    assert say.saved == []


@pytest.mark.parametrize("reply", ["no", "yes but make it 90", "don't do it", "what is my name", ""])
def test_anything_but_a_plain_yes_cancels(say, reply):
    say("update attendance", UPDATE)
    say(reply, UPDATE)
    assert say.saved == []


def test_yes_only_covers_what_was_read_out(say):
    say("update attendance", UPDATE)
    say("yes", ("remove_student", {"reg_no": "21XX1A0501"}))
    say("yes", ("update_student_data", {"reg_no": "21XX1A0501", "fields": {"cgpa": 10}}))
    assert say.saved == []


def test_yes_from_another_user_or_session_does_not_count(say):
    say("update attendance", UPDATE)
    say("yes", UPDATE, uid="f2")
    say("yes", UPDATE, session="s2")
    assert say.saved == []


def test_students_cannot_stage_changes(say):
    assert "Permission denied" in say("set my attendance to 100", UPDATE, role="student")[0]


def test_internal_errors_are_not_shown_to_users(monkeypatch):
    async def broken_agent(**kwargs):
        raise RuntimeError("Incorrect API key provided: sk-secret")

    monkeypatch.setattr(chat_graph, "run_agent", broken_agent)
    result = asyncio.run(chat_graph.run_chat_graph(
        original_message="hi", query="hi", history=[], uid="f1", reg_no=None, role="faculty"
    ))
    assert result["status"] == "error"
    assert "sk-secret" not in str(result)


@pytest.mark.parametrize("cypher", [
    "MATCH (s:Student) SET s.cgpa = 10 RETURN s",
    "MATCH (s:Student) DETACH DELETE s RETURN 1",
    "LOAD CSV FROM 'http://example.com/x' AS row RETURN row",
    "CALL db.labels() YIELD label RETURN label",
    "MATCH (u:User) RETURN u",
])
def test_search_rejects_anything_but_student_reads(monkeypatch, cypher):
    monkeypatch.setattr(db_client, "driver", object())
    monkeypatch.setattr(db_client, "_ensure_connection", lambda: None)
    assert "not allowed" in db_client.query_students(cypher)["error"]


@pytest.mark.parametrize("text", [
    "NEO4J_PASSWORD=abcDEF123456ghiJKL789",
    "key: sk-abcdefghijklmnopqrstuvwxyz123456",
    "-----BEGIN RSA PRIVATE KEY-----",
])
def test_files_with_credentials_are_not_indexed(monkeypatch, tmp_path, text):
    monkeypatch.setattr(ingest, "get_embeddings", lambda: pytest.fail("should stop before embedding"))
    monkeypatch.setattr(ingest.settings, "chroma_dir", tmp_path / "chroma")
    path = tmp_path / "notes.txt"
    path.write_text(text)
    with pytest.raises(ValueError, match="password or key"):
        ingest.ingest_document(path)


def test_ordinary_text_about_passwords_is_fine():
    assert not ingest._SECRET.search("Password: must have eight characters. Collect your token at the office.")


@pytest.fixture
def upload(client, monkeypatch, tmp_path):
    user = AuthUser(uid="f1", role_hint="faculty", faculty_id_hint="F001")
    monkeypatch.setattr("backend.api.upload.verify_firebase_token", lambda _: user)
    monkeypatch.setattr("backend.api.upload.db_client.get_user_profile", lambda _: {"role": "faculty"})
    monkeypatch.setattr("backend.api.upload.settings.upload_dir", tmp_path)
    monkeypatch.setattr("backend.api.upload.settings.max_upload_bytes", 1000)

    def _upload(content=b"hello", visibility="student", name="notes.txt"):
        return client.post(
            "/api/upload", data={"visibility": visibility}, files={"file": (name, io.BytesIO(content), "text/plain")}
        ).status_code

    return _upload


def test_upload_limits(upload, tmp_path):
    assert upload(b"x" * 1001) == 413
    assert upload(visibility="facutly") == 400
    assert upload(name="run.exe") == 400
    assert upload(b"password = hunter2hunter2hunter2") == 400
    assert list(tmp_path.iterdir()) == []


def test_unknown_visibility_is_treated_as_staff_only():
    assert ingest._normalize_visibility("public") == "faculty"


def test_rate_limit(monkeypatch):
    from backend.api import chat

    chat._RECENT_REQUESTS.clear()
    monkeypatch.setattr(chat.settings, "chat_requests_per_minute", 2)
    assert [chat._over_rate_limit("u1") for _ in range(3)] == [False, False, True]
    assert chat._over_rate_limit("u2") is False


@pytest.mark.parametrize("verified, linked", [(True, True), (False, False)])
def test_only_a_verified_email_links_to_a_student(monkeypatch, verified, linked):
    queries = []

    class Result:
        def __init__(self, row):
            self.row = row

        def single(self):
            return self.row

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def run(self, query, **params):
            queries.append(query)
            if "IS_STUDENT" in query:
                return Result({"reg_no": "21XX1A0501"})
            return Result({"role": "student", "reg_no": None, "name": None})

    class Driver:
        def session(self):
            return Session()

    def no_firestore():
        raise RuntimeError("offline")

    monkeypatch.setattr("backend.core.firebase_app.get_firestore_client", no_firestore)
    monkeypatch.setattr(db_client, "driver", Driver())
    monkeypatch.setattr(db_client, "_ensure_connection", lambda: None)
    user = AuthUser(uid="x", email="21xx1a0501@example.edu", email_verified=verified)
    assert ("reg_no" in db_client.get_user_profile(user)) is linked


@pytest.mark.parametrize("page", ["login", "dashboard", "profile", "documents", "rag-admin", "observability"])
def test_pages_are_filled_in_from_settings(client, page):
    html = client.get(f"/{page}").text
    assert not re.search(r"\{\{[A-Z_]+\}\}", html)
    assert "AskDept" in html


def test_browser_config_has_no_secrets(client, monkeypatch):
    monkeypatch.setattr("backend.main.settings.openai_api_key", "sk-do-not-leak")
    body = client.get("/config.js")
    assert body.headers["content-type"].startswith("text/javascript")
    assert "firebaseConfig" in body.text and "sk-do-not-leak" not in body.text


def test_embeddings_are_batched_in_order(monkeypatch):
    from types import SimpleNamespace

    from backend.rag import embeddings

    sizes = []

    def create(model, input):
        sizes.append(len(input))
        return SimpleNamespace(data=[SimpleNamespace(embedding=[float(text)]) for text in input])

    monkeypatch.setattr(embeddings.settings, "openai_api_key", "test")
    client = embeddings.Embeddings()
    client._client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    assert client.embed_documents([str(i) for i in range(300)]) == [[float(i)] for i in range(300)]
    assert sizes == [256, 44]

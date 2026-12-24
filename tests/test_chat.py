import pytest

from backend.auth.firebase_auth import AuthUser


@pytest.fixture
def ask(client, monkeypatch):
    def _ask(message, *, profile=None):
        # A role with no matching claim sends the request down the profile lookup path.
        user = AuthUser(uid="uid-1", email="student.test@example.edu")
        monkeypatch.setattr("backend.api.chat._AUTH_CONTEXT_CACHE", {})
        monkeypatch.setattr("backend.api.chat.verify_firebase_token", lambda _: user)
        monkeypatch.setattr("backend.api.chat.db_client.get_user_profile", lambda _: profile)
        response = client.post(
            "/chat", json={"message": message, "stream": False}, headers={"Authorization": "Bearer t"}
        )
        assert response.status_code == 200
        return response.json()

    return _ask


def test_empty_message(ask):
    assert ask("")["status"] == "needs_clarification"


def test_unknown_user(ask):
    assert ask("What is my CGPA?")["error"] == "profile_not_found"


def test_student_without_reg_no(ask):
    assert ask("What is my CGPA?", profile={"role": "student"})["error"] == "profile_not_linked"


def test_answer_carries_the_callers_identity(ask, monkeypatch):
    seen = {}

    async def fake_graph(**kwargs):
        seen.update(kwargs)
        return {"status": "answered", "intent": "agent", "answer": "8.5", "tool_used": None}

    monkeypatch.setattr("backend.api.chat.run_chat_graph", fake_graph)
    monkeypatch.setattr("backend.llm.alerts.generate_login_alert", lambda *args: None)
    body = ask("What is my CGPA?", profile={"role": "student", "reg_no": "21xx1a0501"})
    assert body["answer"] == "8.5"
    assert (seen["role"], seen["reg_no"]) == ("student", "21XX1A0501")

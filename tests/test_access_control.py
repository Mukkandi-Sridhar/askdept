import asyncio
from pathlib import Path

import pytest

from backend.auth.firebase_auth import AuthUser
from backend.mcp import server

REG_NO = "21XX1A0501"
OTHER = "21XX1A0502"


def call_tool(name, arguments=None, *, role, reg_no=None):
    async def run():
        result = await server.process_tool_call(
            name, arguments or {}, actor_uid=f"{role}-uid", actor_role=role, actor_reg_no=reg_no
        )
        await asyncio.gather(*server._audit_tasks)
        return result[0].text

    return asyncio.run(run())


@pytest.mark.parametrize("tool, arguments", [
    ("update_student_data", {"reg_no": REG_NO, "fields": {"cgpa": 9.9}}),
    ("add_student", {"data": {"reg_no": REG_NO}}),
    ("remove_student", {"reg_no": REG_NO}),
    ("list_students", {}),
    ("search_students", {"cypher": "MATCH (s:Student) RETURN s"}),
    ("get_student_schema", {}),
    ("get_audit_log", {}),
    ("delete_department_document", {"filename": "syllabus.pdf"}),
])
def test_students_cannot_use_staff_tools(tool, arguments):
    assert "permission denied" in call_tool(tool, arguments, role="student", reg_no=REG_NO).lower()


def test_student_cannot_read_another_students_profile():
    assert "permission denied" in call_tool(
        "get_student_profile", {"query": OTHER}, role="student", reg_no=REG_NO
    ).lower()


def test_student_name_lookup_is_forced_to_self(monkeypatch):
    looked_up = []
    monkeypatch.setattr(
        server.db_client, "find_student_by_query", lambda q: looked_up.append(q) or [{"reg_no": REG_NO}]
    )
    call_tool("get_student_profile", {"query": "Arjun"}, role="student", reg_no=REG_NO)
    assert looked_up == [REG_NO]


def test_profile_resource_is_limited_to_own_record(monkeypatch):
    monkeypatch.setattr(server.db_client, "get_student_data", lambda reg_no: {"reg_no": reg_no})

    async def read(reg_no):
        server.set_mcp_actor_context("uid", "student", REG_NO)
        return await server.read_resource(f"academic://profile/{reg_no}")

    assert REG_NO in asyncio.run(_unwrap(read(REG_NO)))
    with pytest.raises(PermissionError):
        asyncio.run(_unwrap(read(OTHER)))


async def _unwrap(coro):
    return str(await coro)


def test_faculty_update_is_saved_and_audited(monkeypatch, audit_log):
    monkeypatch.setattr(server.db_client, "update_student_data", lambda reg_no, fields: True)
    monkeypatch.setattr(server.db_client, "get_student_data", lambda reg_no: {"reg_no": reg_no})
    text = call_tool("update_student_data", {"reg_no": REG_NO, "fields": {"attendance": "85%"}}, role="faculty")
    assert '"status": "updated"' in text
    assert audit_log == [("faculty-uid", "faculty", "update_student", REG_NO, {"attendance": 85}, "success")]


def test_identity_fields_cannot_be_updated():
    text = call_tool("update_student_data", {"reg_no": REG_NO, "fields": {"role": "hod"}}, role="faculty")
    assert "no valid fields" in text


@pytest.mark.parametrize("role, status", [("student", 403), ("faculty", 200), ("hod", 200)])
def test_admin_api_needs_a_staff_role(client, monkeypatch, role, status):
    monkeypatch.setattr("backend.api.admin.verify_firebase_token", lambda _: AuthUser(uid="u", role_hint=role))
    monkeypatch.setattr("backend.api.admin.db_client.list_all_students", lambda: [])
    assert client.get("/api/admin/students").status_code == status


def test_dev_tokens_are_rejected_outside_dev_mode(client):
    assert client.get("/api/admin/students", headers={"Authorization": "Bearer dev:FACULTY"}).status_code != 200


def test_users_cannot_write_their_own_role_document():
    rules = (Path(__file__).resolve().parent.parent / "firestore.rules").read_text()
    users_block = rules.split("match /users/{userId}")[1].split("}")[0]
    assert "allow write: if false" in users_block

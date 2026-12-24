# Tools and API

## Tools

The assistant can only act through these tools. They are defined in [backend/mcp/server.py](../backend/mcp/server.py), which checks the caller's role on every call.

| Tool | Students | Faculty | What it does |
|---|---|---|---|
| `get_student_profile` | own record | yes | One student's record, by register number or name |
| `search_department_documents` | student documents | yes | Finds passages in uploaded documents |
| `list_documents` | student documents | yes | Lists uploaded documents |
| `search_resumes` | contact details removed | yes | Finds students by skill, project or internship |
| `list_students` | no | yes | Lists all students |
| `search_students` | no | yes | Runs a read-only Cypher query |
| `get_student_schema` | no | yes | Lists the fields a student record has |
| `get_audit_log` | no | yes | Recent changes |
| `add_student`, `update_student_data`, `remove_student` | no | after a "yes" | Changes student records |
| `delete_department_document` | no | after a "yes" | Removes a document and its index entries |

## MCP

MCP clients connect over SSE at `/mcp/sse` and send the same `Authorization: Bearer <token>` header as the web app. The token decides the role. The "yes" step belongs to the chat agent and does not apply here, so use a client that asks before it runs a tool.

## HTTP

Send `Authorization: Bearer <Firebase ID token>`. With `AUTH_MODE=dev`, `dev:FACULTY` or `dev:<register number>` also works. `python scripts/get_id_token.py --help` shows how to get a real token from the command line.

| Endpoint | Use |
|---|---|
| `POST /chat` | Ask a question |
| `GET /session-history` | Past conversations |
| `GET /me` | The signed-in user's role and profile |
| `POST /api/upload`, `GET /api/documents`, `DELETE /api/documents/{filename}` | Documents |
| `POST /api/resume/upload`, `GET /api/resume/mine`, `DELETE /api/resume/mine` | Resumes |
| `/api/admin/students` | Student records, faculty only |
| `POST /alexa` | Alexa requests, signed by Amazon |
| `GET /health` | Health check |

`POST /chat` takes `message`, and optionally `session_id`, `history` and `stream`. It streams server-sent events unless `stream` is `false`. Send the same `session_id` with a follow-up "yes", or the server won't know what you are confirming.

The full schema is at `/docs` on a running server.

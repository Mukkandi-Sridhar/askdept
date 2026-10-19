import json
import logging
import asyncio
import contextvars
from pathlib import Path

from mcp.server import Server
from mcp.types import (
    Resource,
    Tool,
    TextContent,
    ImageContent,
    EmbeddedResource,
)
from pydantic import AnyUrl

from backend.database.neo4j_client import db_client
from backend.rag.retrieve import retrieve_documents as retrieve_documents_from_rag
from backend.database.validation import validate_student, validate_student_update
from backend.core.config import settings
from backend.core.policy import can_manage_documents, can_mutate_student_data, can_run_analytics, normalize_role

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("academic-mcp")

# Create the MCP Server
app = Server("academic-mcp")

# Identity of the caller driving the current MCP protocol session (SSE/messages
# transport). handle_call_tool() has no direct access to the HTTP request, so
# backend.main sets this once per connection, right after verifying the
# Firebase token, and the contextvar carries it through to every tool call
# made on that connection/task.
_ACTOR_CONTEXT: contextvars.ContextVar[tuple[str, str, str | None]] = contextvars.ContextVar(
    "mcp_actor_context", default=("internal", "system", None)
)


def set_mcp_actor_context(uid: str, role: str, reg_no: str | None) -> None:
    _ACTOR_CONTEXT.set((uid, role, reg_no))
SUPPORTED_DOCUMENT_EXTENSIONS = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".txt", ".csv", ".jpg", ".jpeg", ".png"}  # FIXED: list every upload extension supported by ingestion.

@app.list_resources()
async def list_resources() -> list[Resource]:
    """List available academic resources."""
    return [
        Resource(
            uri=AnyUrl("academic://config"),
            name="Department AI Configuration",
            description="Global settings and status of the department assistant.",
            mimeType="application/json",
        )
    ]

@app.read_resource()
async def read_resource(uri: AnyUrl) -> str:
    """Read specific academic resources."""
    if str(uri) == "academic://config":
        return json.dumps({
            "name": "Department AI",
            "version": "1.0.0-mcp",
            "capabilities": ["student_lookup", "rag_search", "admin_ops"]
        })
    
    if str(uri).startswith("academic://profile/"):
        reg_no = str(uri).split("/")[-1].upper()
        data = db_client.get_student_data(reg_no)
        if not data:
            raise ValueError(f"Student {reg_no} not found")
        return json.dumps(data, indent=2, default=str)
    
    raise ValueError(f"Unknown resource: {uri}")

@app.list_tools()
async def list_tools() -> list[Tool]:
    """List available academic tools."""
    tools = [
        Tool(
            name="get_student_profile",
            description="Retrieve the complete academic profile for a student. Accepts either a Registration Number (e.g. 21XX1A0501) or a student name (e.g. Sridhar). The system automatically determines which type of query it is.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Registration Number OR student name. Examples: '21XX1A0501' or 'Sridhar' or 'Ammar'"}
                },
                "required": ["query"]
            }
        ),
        Tool(
            name="get_student_schema",
            description="Get available Student properties and inferred types from Neo4j (dynamic schema).",
            inputSchema={
                "type": "object",
                "properties": {},
                "required": []
            }
        ),
        Tool(
            name="search_department_documents",
            description=(
                "Search department documents for any question about college rules, attendance, "
                "credits, grading, exams, syllabus, timetable, circulars, fee structure, lab "
                "schedules, deadlines, or any uploaded department PDF. Use this tool whenever "
                "the question is about department-specific content you would not know from "
                "general knowledge. Always call this before answering such questions."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The user's full question in natural language, e.g. 'who is the principal of EIT', not a single keyword"}
                },
                "required": ["query"]
            }
        ),
        Tool(
            name="list_documents",
            description="List all available uploaded department documents.",
            inputSchema={
                "type": "object",
                "properties": {},
                "required": []
            }
        ),
        Tool(
            name="delete_department_document",
            description="Delete a document from uploads and vector index.",
            inputSchema={
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "PDF filename to delete"}
                },
                "required": ["filename"]
            }
        )
    ]
    
    if settings.enable_faculty_tools:
        tools.extend([
            Tool(
                name="update_student_data",
                description=(
                    "Update specific fields of an existing student record. Accept either "
                    "{reg_no, fields} or natural edit args {student_identifier, field, value}. "
                    "Faculty may create or update arbitrary Student properties as needed. "
                    "Protected identity/security fields such as reg_no, uid, role, passwords, tokens, and secrets are not editable here."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "reg_no": {"type": "string", "description": "Student registration number when known"},
                        "fields": {"type": "object", "description": "Any Student properties to update, for example {\"cgpa\": 8.5, \"attendance\": 80, \"mentor\": \"Dr Rao\"}"},
                        "student_identifier": {"type": "string", "description": "Registration number or student name"},
                        "field": {"type": "string", "description": "Single Student property to update, for example cgpa, backlogs, attendance, mentor, section"},
                        "value": {"description": "New value for the single field"}
                    },
                    "required": []
                }
            ),
            Tool(
                name="add_student",
                description="Add a new student record.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "data": {"type": "object", "description": "Full student record"}
                    },
                    "required": ["data"]
                }
            ),
            Tool(
                name="remove_student",
                description="Remove a student record.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "reg_no": {"type": "string"}
                    },
                    "required": ["reg_no"]
                }
            ),
            Tool(
                name="list_students",
                description="List all students.",
                inputSchema={
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            ),
            Tool(
                name="search_students",
                description=(
                    "Advanced read-only search using Cypher query. Use for filters, counts, "
                    "comparisons, and partial/fuzzy student name searches. For name searches "
                    "always use case-insensitive Cypher such as "
                    "WHERE toLower(coalesce(s.name, '')) CONTAINS toLower('eranna'). "
                    "Student properties are dynamic; known common fields include reg_no, name, "
                    "email, gender, cgpa, backlogs, attendance, category, updated_at."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "cypher": {"type": "string", "description": "Read-only Cypher query. Example: MATCH (s:Student) WHERE toLower(coalesce(s.name, '')) CONTAINS toLower('eranna') RETURN s.reg_no, s.name"}
                    },
                    "required": ["cypher"]
                }
            ),
            Tool(
                name="get_audit_log",
                description="Fetch recent faculty/HOD audit log entries.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "description": "Maximum entries to return"}
                    },
                    "required": []
                }
            )
        ])

    tools.append(  # RESUME-ADDED
        Tool(  # RESUME-ADDED
            name="search_resumes",  # RESUME-ADDED
            description=(  # RESUME-ADDED
                "Search student resumes. Use when asked about who has "  # RESUME-ADDED
                "specific skills, internships, certifications, projects, "  # RESUME-ADDED
                "or work experience. Examples: 'who did internship at "  # RESUME-ADDED
                "Microsoft', 'who knows React', 'who has AWS certification', "  # RESUME-ADDED
                "'which students worked at a startup', 'who can help me "  # RESUME-ADDED
                "with Python'. Faculty see full resume content. Students "  # RESUME-ADDED
                "see classmate names and skill snippets only (no PII)."  # RESUME-ADDED
            ),  # RESUME-ADDED
            inputSchema={  # RESUME-ADDED
                "type": "object",  # RESUME-ADDED
                "properties": {  # RESUME-ADDED
                    "query": {  # RESUME-ADDED
                        "type": "string",  # RESUME-ADDED
                        "description": "Natural language skills or experience query",  # RESUME-ADDED
                    }  # RESUME-ADDED
                },  # RESUME-ADDED
                "required": ["query"],  # RESUME-ADDED
            },  # RESUME-ADDED
        )  # RESUME-ADDED
    )  # RESUME-ADDED

    return tools

@app.call_tool()
async def handle_call_tool(name: str, arguments: dict | None) -> list[TextContent | ImageContent | EmbeddedResource]:
    """Execute an academic tool (MCP entry point)."""
    actor_uid, actor_role, actor_reg_no = _ACTOR_CONTEXT.get()
    return await process_tool_call(
        name,
        arguments or {},
        actor_uid=actor_uid,
        actor_role=actor_role,
        actor_reg_no=actor_reg_no,
    )


async def _normalize_update_arguments(arguments: dict) -> tuple[str, dict[str, object], str | None]:
    """Accept both strict and natural edit tool arguments."""
    identifier = str(
        arguments.get("reg_no")
        or arguments.get("student_identifier")
        or arguments.get("student")
        or arguments.get("query")
        or ""
    ).strip()

    fields = arguments.get("fields") if isinstance(arguments.get("fields"), dict) else None
    field = str(arguments.get("field") or "").strip().lower()
    if fields is None and field:
        fields = {field: arguments.get("value")}
    fields = fields or {}

    if not identifier:
        return "", fields, "Error: student identifier required."
    if not fields:
        return identifier.upper(), fields, "Error: fields to update are required."

    reg_no = identifier.upper()
    looks_like_name = not any(ch.isdigit() for ch in identifier) or " " in identifier
    if looks_like_name:
        matches = await asyncio.to_thread(db_client.find_student_by_query, identifier)
        if not matches:
            return "", fields, f"No student found matching: {identifier}"
        if len(matches) > 1:
            summary = [f"{r.get('reg_no', '?')} - {r.get('name', 'Unknown')}" for r in matches[:5]]
            return "", fields, "Multiple matches found:\n" + "\n".join(summary) + "\nPlease specify Registration Number."
        reg_no = str(matches[0].get("reg_no", identifier)).strip().upper()

    return reg_no, fields, None


async def process_tool_call(
    name: str,
    arguments: dict,
    *,
    actor_uid: str = "internal",
    actor_role: str = "system",
    actor_reg_no: str | None = None,
    prefetched_documents: list[dict] | None = None,
) -> list[TextContent | ImageContent | EmbeddedResource]:
    """Internal logic for executing tools, shared by MCP and Graph.

    RBAC is enforced here, at the tool boundary itself, so it applies
    uniformly whether the call arrives from the internal chat agent or
    directly over the MCP protocol (/mcp/sse, /mcp/messages).
    """
    try:
        arguments = dict(arguments or {})
        arguments.pop("_actor_uid", None)
        arguments.pop("_role", None)
        arguments.pop("role", None)
        role = normalize_role(actor_role, default="system")
        reg_no = str(actor_reg_no).strip().upper() if actor_reg_no else None

        def _forbidden(message: str = "Permission denied for this tool.") -> list[TextContent]:
            return [TextContent(type="text", text=message)]

        def _require_policy(check: bool) -> list[TextContent] | None:
            if not check:
                return _forbidden()
            return None

        if name == "get_student_profile":
            query = arguments.get("query", "").strip()
            if not query:
                return [TextContent(type="text", text="Error: Query required.")]

            if role == "student":
                if not reg_no:
                    return _forbidden("Permission denied: your student profile is not linked.")
                requested = query.strip().upper()
                if requested and requested != reg_no and any(ch.isdigit() for ch in requested):
                    return _forbidden("Permission denied: You can only access your own academic records.")
                # Ownership enforcement: a student's profile lookups are always forced to self,
                # whether they searched by reg-no or by (their own) name.
                query = reg_no

            results = await asyncio.to_thread(db_client.find_student_by_query, query)
            if not results:
                return [TextContent(type="text", text=f"No student found matching: {query}")]

            if len(results) == 1:
                return [TextContent(type="text", text=json.dumps(results[0], indent=2, default=str))]
            else:
                summary = [f"{r.get('reg_no', '?')} — {r.get('name', 'Unknown')}" for r in results]
                return [TextContent(
                    type="text",
                    text=f"Multiple matches found:\n" + "\n".join(summary) + "\n\nPlease specify Registration Number."
                )]

        elif name == "get_student_schema":
            denied = _require_policy(can_run_analytics(role))
            if denied:
                return denied
            schema = await asyncio.to_thread(db_client.get_student_schema)
            return [TextContent(type="text", text=json.dumps(schema, indent=2, default=str))]

        elif name == "search_department_documents":
            query = arguments.get("query", "")
            if not query:
                return [TextContent(type="text", text="Error: Query required.")]
            
            # A search already run in parallel for this question is reused; if it found nothing, search
            # again with the agent's (often better-phrased) query.
            docs = prefetched_documents or await retrieve_documents_from_rag(query, role=role)
            if not docs:
                return [TextContent(type="text", text="No relevant documents found.")]
            
            results = []
            for i, doc in enumerate(docs[:3], start=1):
                source = doc.get("source") or {}
                results.append({
                    "source_number": i,
                    "filename": source.get("document", "Unknown"),
                    "page": source.get("page"),
                    "chunk_index": source.get("chunk_index"),
                    "visibility": source.get("visibility", role),
                    "score": doc.get("score"),
                    "matched_terms": doc.get("matched_terms", []),
                    "text": doc.get("text", ""),
                })
            payload = {
                "query": query,
                "role_used_for_visibility": role,
                "result_count": len(results),
                "results": results,
            }
            return [TextContent(type="text", text=json.dumps(payload, indent=2, default=str))]

        elif name == "list_documents":
            docs = [] if not settings.upload_dir.exists() else sorted(  # FIXED: keep missing upload dirs from raising while listing supported types.
                f.name  # FIXED: expose only filenames, matching the previous API shape.
                for f in settings.upload_dir.iterdir()  # FIXED: inspect all uploads instead of only PDFs.
                if f.is_file() and f.suffix.lower() in SUPPORTED_DOCUMENT_EXTENSIONS  # FIXED: include every supported extension.
            )  # FIXED: complete sorted supported document listing.
            return [TextContent(type="text", text=json.dumps(docs, indent=2))]

        elif name == "delete_department_document":
            denied = _require_policy(can_manage_documents(role))
            if denied:
                return denied
            filename = str(arguments.get("filename", "")).strip()
            if not filename: return [TextContent(type="text", text="Error: filename required.")]
            filename = Path(filename).name  # FIXED: align filesystem and Chroma source cleanup on the stored basename.
            file_path = settings.upload_dir / filename  # FIXED: reuse the sanitized basename for deletion.
            if file_path.exists(): file_path.unlink()
            from backend.rag.chroma_store import COLLECTION_NAME, get_chroma_client  # FIXED: access Chroma for chunk cleanup after file deletion.
            client = get_chroma_client()  # FIXED: reuse existing Chroma client when available.
            if client:  # FIXED: skip vector cleanup gracefully when Chroma is unavailable.
                col = client.get_or_create_collection(COLLECTION_NAME)  # FIXED: get the department document collection for cleanup.
                col.delete(where={"source": filename})  # FIXED: remove chunks associated with the deleted source file.
            return [TextContent(type="text", text=f"Deleted {filename}")]

        elif name == "update_student_data":
            denied = _require_policy(can_mutate_student_data(role))
            if denied:
                return denied
            reg_no, raw_fields, error = await _normalize_update_arguments(arguments)
            if error:
                return [TextContent(type="text", text=error)]
            fields = validate_student_update(raw_fields)
            if not fields:
                requested = ", ".join(sorted(str(key) for key in (raw_fields or {}).keys())) or "none"
                return [TextContent(
                    type="text",
                    text=(
                        "Error: no valid fields to update. "
                        f"Requested fields: {requested}. "
                        "The requested fields may be empty or protected identity/security fields."
                    ),
                )]
            success = await asyncio.to_thread(db_client.update_student_data, reg_no, fields)
            if not success:
                return [TextContent(type="text", text=f"Failed: student {reg_no} was not updated.")]
            updated = await asyncio.to_thread(db_client.get_student_data, reg_no)
            payload = {
                "status": "updated",
                "reg_no": reg_no,
                "updated_fields": fields,
                "student": updated or {},
            }
            return [TextContent(type="text", text=json.dumps(payload, indent=2, default=str))]

        elif name == "add_student":
            denied = _require_policy(can_mutate_student_data(role))
            if denied:
                return denied
            success = await asyncio.to_thread(db_client.add_student, validate_student(arguments.get("data", {})))
            return [TextContent(type="text", text="Success" if success else "Failed")]

        elif name == "remove_student":
            denied = _require_policy(can_mutate_student_data(role))
            if denied:
                return denied
            reg_no = arguments.get("reg_no", "").strip().upper()
            success = await asyncio.to_thread(db_client.remove_student, reg_no)
            return [TextContent(type="text", text="Success" if success else "Failed")]

        elif name == "list_students":
            denied = _require_policy(can_run_analytics(role))
            if denied:
                return denied
            students = await asyncio.to_thread(db_client.list_all_students)
            return [TextContent(type="text", text=json.dumps(students, indent=2, default=str))]

        elif name == "search_students":
            denied = _require_policy(can_run_analytics(role))
            if denied:
                return denied
            cypher = arguments.get("cypher", "").strip()
            if not cypher:
                return [TextContent(type="text", text="Error: Cypher query required.")]
            
            # Execute with query retry logic (max 1 retry)
            result = await asyncio.to_thread(db_client.query_students, cypher)
            
            if result.get("error") and result.get("suggestion") == "retry":
                return [TextContent(
                    type="text", 
                    text=f"Cypher Error: {result['error']}\nSuggestion: Correct the syntax and try once more."
                )]
            
            if result.get("error"):
                return [TextContent(type="text", text=f"Search Failed: {result['error']}")]
            
            data = result.get("data", [])
            if not data:
                return [TextContent(type="text", text="No records matched the criteria.")]
                
            return [TextContent(type="text", text=json.dumps(data, indent=2, default=str))]

        elif name == "get_audit_log":
            denied = _require_policy(can_run_analytics(role))
            if denied:
                return denied
            limit = int(arguments.get("limit") or 20)
            entries = await asyncio.to_thread(db_client.get_audit_log, limit)
            return [TextContent(type="text", text=json.dumps(entries, indent=2, default=str))]

        elif name == "search_resumes":  # RESUME-ADDED
            query = str(arguments.get("query") or "").strip()  # RESUME-ADDED
            if not query:  # RESUME-ADDED
                return [TextContent(type="text", text="Error: query required.")]  # RESUME-ADDED
            from backend.api.resume import _search_resumes  # RESUME-ADDED
            results = await asyncio.to_thread(_search_resumes, query, role=role, k=5)  # RESUME-ADDED
            # Semantic search always returns the nearest resumes, even when the query names a student
            # who never uploaded one; report named students' actual upload status so it isn't misattributed.
            named = await asyncio.to_thread(db_client.find_student_by_query, query)
            named_students = [
                {"name": s.get("name"), "reg_no": s.get("reg_no"), "has_uploaded_resume": bool(s.get("has_resume"))}
                for s in named[:5]
            ]
            if not results:  # RESUME-ADDED
                return [TextContent(  # RESUME-ADDED
                    type="text",  # RESUME-ADDED
                    text=(  # RESUME-ADDED
                        "No student resumes matched that query. "  # RESUME-ADDED
                        "Students may not have uploaded resumes yet."  # RESUME-ADDED
                    ),  # RESUME-ADDED
                )]  # RESUME-ADDED
            payload = {  # RESUME-ADDED
                "query": query,  # RESUME-ADDED
                "role_used": role,  # RESUME-ADDED
                "result_count": len(results),  # RESUME-ADDED
                "note": (  # RESUME-ADDED
                    "Full resume content returned (faculty view)."  # RESUME-ADDED
                    if role in {"faculty", "hod", "admin"}  # RESUME-ADDED
                    else "Peer names and skill snippets only (student view). Contact info is hidden."  # RESUME-ADDED
                ),  # RESUME-ADDED
                "results": results,  # RESUME-ADDED
            }  # RESUME-ADDED
            if named_students:
                payload["named_students"] = named_students
                payload["attribution"] = (
                    "Each result belongs only to its student_name. A named student with "
                    "has_uploaded_resume=false has no resume; never attribute other students' results to them."
                )
            return [TextContent(type="text", text=json.dumps(payload, indent=2, default=str))]  # RESUME-ADDED

        raise ValueError(f"Unknown tool: {name}")

    except Exception as e:
        logger.error(f"Tool {name} execution failed: {e}")
        return [TextContent(type="text", text=f"Error: {str(e)}")]

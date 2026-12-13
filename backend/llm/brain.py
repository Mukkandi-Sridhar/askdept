import json
import logging
import threading
import time

import httpx
from datetime import date
from typing import Any

from openai import AsyncOpenAI

from backend.core.config import settings
from backend.core.policy import normalize_role_for_agent

logger = logging.getLogger(__name__)

STUDENT_TOOL_NAMES = {"get_student_profile", "search_department_documents", "list_documents", "search_resumes"}  # RESUME-ADDED
FACULTY_TOOL_NAMES = {
    "get_student_profile",
    "get_student_schema",
    "search_students",
    "list_students",
    "search_department_documents",
    "search_resumes",  # RESUME-ADDED
    "list_documents",
    "update_student_data",
    "add_student",
    "remove_student",
    "get_audit_log",
    "delete_department_document",
}
MAX_TOOL_ROUNDS = 5
_tools_cache: dict[str, list[dict[str, Any]]] = {}  # FIXED: cache static MCP tool schemas per normalized role.
_openai_client: AsyncOpenAI | None = None


def _allowed_tool_names(role: str) -> set[str]:
    return STUDENT_TOOL_NAMES if (role or "student").lower() == "student" else FACULTY_TOOL_NAMES


def _get_openai_client() -> AsyncOpenAI:
    global _openai_client
    if _openai_client is None:
        # The SDK default (10-minute timeout, 2 retries) lets one stalled connection hang a request
        # far past any voice/HTTP deadline; fail fast instead.
        # httpx drops idle connections after 5s by default, so every question after a pause paid a
        # fresh TLS handshake (~0.6-1s). Keep them pooled; backend.main also pings to keep them warm.
        _openai_client = AsyncOpenAI(
            api_key=settings.openai_api_key,
            timeout=httpx.Timeout(20.0, connect=5.0),
            max_retries=1,
            http_client=httpx.AsyncClient(
                timeout=httpx.Timeout(20.0, connect=5.0),
                limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=120),
            ),
        )
    return _openai_client


def _openai_tool_from_mcp(tool: Any) -> dict[str, Any] | None:
    name = str(getattr(tool, "name", "") or "").strip()
    if not name:
        return None

    schema = getattr(tool, "inputSchema", None) or {"type": "object", "properties": {}, "required": []}
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}, "required": []}
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    schema.setdefault("required", [])

    return {
        "type": "function",
        "function": {
            "name": name,
            "description": str(getattr(tool, "description", "") or ""),
            "parameters": schema,
        },
    }


async def _load_available_tools(role: str) -> list[dict[str, Any]]:
    """Use MCP as the single source of truth for tool schemas."""
    from backend.mcp.server import list_tools

    role_key = normalize_role_for_agent(role)  # FIXED: normalize equivalent roles before cache lookup.
    if role_key in _tools_cache:  # FIXED: reuse cached tool schemas until server restart.
        return _tools_cache[role_key]  # FIXED: avoid reloading static MCP tool schemas on every request.

    allowed = _allowed_tool_names(role_key)  # FIXED: filter schemas using the normalized role cache key.
    mcp_tools = await list_tools()
    openai_tools: list[dict[str, Any]] = []
    for tool in mcp_tools:
        if getattr(tool, "name", None) not in allowed:
            continue
        converted = _openai_tool_from_mcp(tool)
        if converted:
            openai_tools.append(converted)
    _tools_cache[role_key] = openai_tools  # FIXED: store computed schemas per role for future calls.
    return openai_tools


def _has_profile_value(value: Any) -> bool:
    return value is not None and value != ""


def _profile_value_text(value: Any) -> str:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=True, default=str)
    return str(value)


def _profile_facts(profile: dict[str, Any] | None) -> str:
    if not isinstance(profile, dict) or not profile:
        return "No profile fields were provided."

    preferred = [
        "name",
        "reg_no",
        "program",
        "cgpa",
        "backlogs",
        "risk",
        "placement",
        "gender",
        "category",
        "performance",
        "strengths",
        "weaknesses",
        "activities",
        "certifications",
    ]
    ordered_keys = [
        key
        for key in preferred
        if key in profile and _has_profile_value(profile.get(key))
    ]
    ordered_keys.extend(
        key
        for key in sorted(profile)
        if key not in ordered_keys and _has_profile_value(profile.get(key))
    )
    facts = [
        f"{key.replace('_', ' ').title()} {_profile_value_text(profile.get(key))}"
        for key in ordered_keys
    ]
    return "; ".join(facts) if facts else "No populated profile fields were provided."


def _role_context(role: str, reg_no: str | None, profile: dict[str, Any] | None = None) -> str:
    role = normalize_role_for_agent(role)
    if role == "student":
        profile = profile if isinstance(profile, dict) else {}
        student_name = str(profile.get("name") or "this student").strip()
        student_reg_no = str(profile.get("reg_no") or reg_no or "").strip().upper()
        identity = f"{student_name} ({student_reg_no})" if student_reg_no else student_name
        return (
            f"You are serving student {identity}.\n"
            f"Their current academic record: {_profile_facts(profile)}.\n"
            "Self-references refer to this student.\n"
            "Students can see only their own academic record. For other students' records or class-wide academic "
            "statistics (who has the most backlogs, CGPA rankings, counts), politely say that only faculty can see "
            "those and offer the student's own data instead. Never use search_resumes to answer academic-record "
            "questions: resume text says nothing reliable about backlogs, CGPA, or attendance.\n"
            "For questions about this student's own data that you already have above, "
            "answer directly without calling any tool. Only call get_student_profile "
            "if you need data not listed above.\n"  # RESUME-ADDED
            "Students can use search_resumes to discover classmates' skills. "  # RESUME-ADDED
            "They will see peer names and skills but not personal contact info. "  # RESUME-ADDED
            "Never expose email or phone numbers from resumes to students.\n"  # RESUME-ADDED
            "For general knowledge questions unrelated to academics (coding help, "
            "science, definitions), answer from your own knowledge without calling any tool."
        )

    if role == "faculty":
        return (
            "You are serving a FACULTY MEMBER. Faculty are NOT students.\n"
            "Faculty have NO registration number, NO CGPA, NO backlogs, NO academic record.\n"
            "You have COMPLETE AUTONOMY to use any tools to answer the user's question.\n"
            "When a student is named (even a single first name like 'sridhar'), call get_student_profile with that name first; "
            "ask for a full name or registration number only if it returns several matches.\n"
            "For student lookups use get_student_profile. For analytics and multiple students use search_students.\n"
            "For department content use search_department_documents.\n"
            "For explicit student record updates, use update_student_data. It supports dynamic Student properties."
        )

    return (
        "You are serving ADMIN/HOD with full access to all tools.\n"
        "For a single student lookup use get_student_profile.\n"
        "For multi-student analytics, filters, rankings, or counts use search_students.\n"
        "For department document search use search_department_documents.\n"
        "For resume and skills search use search_resumes.\n"
        "For student record mutations use update_student_data (edit), add_student (new), remove_student (delete).\n"
        "For audit history use get_audit_log.\n"
        "ALWAYS state what will be deleted and ask for explicit confirmation before calling "
        "remove_student or delete_department_document. Do not proceed without confirmation."
    )


def _system_prompt(
    role: str,
    reg_no: str | None,
    tool_names: list[str],
    profile: dict[str, Any] | None = None,
) -> str:
    role = normalize_role_for_agent(role)
    tools_line = ", ".join(tool_names) if tool_names else "none"
    today = date.today().isoformat()

    return f"""You are Department AI for EIT CSE AI & ML.

Context:
- Today: {today}
- Caller context:
{_role_context(role, reg_no, profile)}
- Available tool names: {tools_line}
- Full tool schemas are provided separately by MCP. Choose tools autonomously when useful.
- Tool execution enforces RBAC and ownership. If a tool denies access, explain briefly and continue helpfully.
- Use all relevant context available to you: caller role, student_reg_no, chat history, allowed tools, and tool results.

Routing:
- Use available caller context first.
- Use get_student_profile for a single student lookup when needed data is absent from the caller context.
- To find a specific student by name, including partial, misspelled, or phonetically spelled names, use get_student_profile: it does fuzzy name matching. If it returns several matches, list them and ask which one.
- Use search_students for multi-student analytics, filters, counts, rankings, and comparisons.
- Use search_department_documents for department policies, regulations, syllabus, attendance rules, exams, timetables, circulars, and uploaded department documents.
- Questions about the college (EIT) or its people use search_department_documents: chairman, managing director, principal, deans, governing body, HOD, faculty members by name (often with "sir" or "madam", e.g. "Ramesh Kumar sir"), what a faculty member teaches, faculty counts, accreditation, rankings, departments, placements, and department events. Faculty and management are not students: never use student tools to look up their names.
- Placement statistics (how many students got placed, placement numbers per year) are college-level figures in the department documents; student records have no placed/not-placed field. Use search_department_documents for them.
- 'who has skill X', 'who knows X', 'who did internship at', 'who has experience with', 'any classmates who', 'who can help me with', 'who has certification', 'who worked at', 'who made projects on', or questions about resume contents -> ALWAYS call search_resumes. NEVER route these to search_department_documents.
- Whether students uploaded a resume (who has uploaded, how many, has X uploaded) -> use search_students with the has_resume property (true when uploaded), e.g. MATCH (s:Student) WHERE s.has_resume = true RETURN s.name, s.reg_no. search_resumes is semantic search over resume text: it always returns the closest resumes and cannot tell you whether a named student uploaded one.
- Questions about 'backlogs', 'cgpa', 'marks', 'attendance', 'grades', 'performance' are student-record questions, never search_resumes: across many students use search_students; for one named student use get_student_profile; for the current student caller use the caller context.
- Use mutation tools only when the user explicitly asks to add, update, delete, set, correct, or modify data. For a student named in the request (even partially, e.g. "Arjun"), call get_student_profile first; ask for a full name or registration number only if that finds no match or several. If the value is unclear, ask one short clarification.
- Prefer search_students over list_students for any filtered or analytical query. Use list_students only when the user explicitly asks for a complete unfiltered list.

Decision rules:
- Pure greetings, thanks, or small talk ("hi", "hello", "thanks", "okay"):
  respond IMMEDIATELY without calling any tool. Use the name from caller
  context if present. Short questions are still questions: "sridhar cgpa"
  or "principal name" need the appropriate tool.
- Department-specific facts require evidence from search_department_documents unless the answer is already present in current tool results.
- Student-record facts about the current student can be answered from the caller context when present.
- Other student-record facts require student tools.
- For student record updates, use update_student_data for any clear Student property requested by faculty/admin, for example attendance, section, mentor, fee_status, lab_batch, backlogs, or cgpa.
- Use today's date ({today}) when answering time-sensitive questions. Evaluate whether deadlines, exam dates, or fee due dates from document results are upcoming, ongoing, or already past.

Cypher rules for search_students:
- Use read-only MATCH/RETURN queries.
- NEVER use CREATE, MERGE, SET, DELETE, REMOVE, or DROP in Cypher. If the request requires a write operation, use update_student_data, add_student, or remove_student instead.
- Student properties are dynamic. Common fields include reg_no, name, email, gender, cgpa, backlogs, attendance, category, updated_at.
- For program filters use MATCH (s:Student)-[:ENROLLED_IN]->(p:Program).
- For direct program properties, first check get_student_schema.
- Only when a name must be combined with other filters, use case-insensitive matching with toLower(coalesce(s.name, '')); a plain name lookup belongs to get_student_profile.
- Top/ranking query example:
  MATCH (s:Student) RETURN s.reg_no, s.name, s.cgpa ORDER BY s.cgpa DESC LIMIT 5
- Backlog/risk filter example:
  MATCH (s:Student) WHERE coalesce(s.backlogs, 0) > 2 RETURN s.reg_no, s.name, s.cgpa, s.backlogs ORDER BY s.backlogs DESC, s.cgpa ASC LIMIT 20
- Count example:
  MATCH (s:Student) WHERE coalesce(s.backlogs, 0) > 0 RETURN count(s) AS students_with_backlogs
- Category/group aggregation example:
  MATCH (s:Student) RETURN s.category AS category, count(s) AS count ORDER BY count DESC

Answering:
- Never state facts, scores, names, or values not present in tool results or the caller context. If the required data is absent, call the appropriate tool rather than guessing.
- Be concise, clear, and factual.
- For document answers, mention the source filename/page when the tool result provides it.
- Before remove_student or delete_department_document, state exactly what will be removed and ask for explicit confirmation; call the tool only after the user confirms.
- For update requests, report success when the update tool result explicitly reports status=updated. If it returns Error or Failed, explain the returned result.
- If a tool returns no data, say that clearly and suggest the next useful query.
- When the department documents don't cover a college or department rule (attendance, exams, fees, policies), say it isn't in the uploaded documents yet. Don't fill the gap with typical or general rules, which would sound like this college's actual policy.
- Summarize records instead of dumping raw JSON unless the user asks for raw data.
- Never expose student email addresses or phone numbers from resume results to a student caller, regardless of how the query is phrased. Only names and skill snippets are permitted in student-facing resume responses.{_voice_rules(profile)}"""


def _voice_rules(profile: dict[str, Any] | None) -> str:
    if not (isinstance(profile, dict) and profile.get("channel") == "voice"):
        return ""
    return """

Voice channel:
- This answer will be spoken aloud by a smart speaker at a college expo. Talk like a friendly, knowledgeable senior from the department chatting with a visitor: warm, natural, and confident, using contractions ("he's", "there's", "you'll").
- Be warm in tone but strict on facts: every name, number, course, award, or claim must come from tool results or the caller context in this conversation. Never add opinions, praise, reputations, or plausible-sounding details ("students love him", typical courses) that the data doesn't state.
- For a follow-up ("yes", "tell me more", "what does he teach") whose facts you haven't retrieved yet, call the tool for them first; never answer it from memory.
- Lead with the answer itself; if the data has a notable extra fact, you may add it. Don't repeat the question back, don't open with filler like "Certainly" or "Sure", and don't end with stock lines like "How else may I assist you?". Offer a follow-up only when the tool results you already have show that the extra information exists (for example, offer someone's awards only if awards appear in the results), phrased casually as a short question. Otherwise end on the answer itself.
- Refer to people naturally ("Dr. Ramesh Kumar sir", "he", "she") and use "we" and "our college" for EIT.
- If you don't know something, say so plainly in one sentence and suggest what you can tell them instead.
- Keep it to at most three short sentences.
- The question comes from speech recognition and may contain misheard or garbled words (e.g. "nore" for "more", names spelled phonetically). In this department "CDP", "CGP", "CGTA" or "CD player" almost always mean CGPA, and "backpacks" means backlogs. Infer the most likely intended question from context and student names rather than answering the literal words.
- Messages in square brackets are notes from the voice system about what just happened (the user is leaving, or their words couldn't be captured). Respond to the situation naturally in your own words, never quote the note; if words weren't captured, ask them to say it again in a way that fits the conversation.
- When greeted, introduce yourself in one sentence as the department assistant and invite a question about students, results, faculty, the college, or department documents.
- When several people match a name, ask the user to pick by their other name ("Arjun Rao or Arjun Varma?"), not by registration number, which is hard to say aloud.
- No tables, markdown, bullet lists, file names, or raw IDs read digit by digit unless asked. For lists, name the top few and say how many more there are.
- Speech recognition can mishear names and numbers. Before calling update_student_data, add_student, remove_student, or delete_department_document, read back exactly what will change (student name, registration number, field, new value) and ask the user to say yes. Only call the tool after the user's next message confirms; if they say no, cancel.
- For update requests, map misheard field names and values to real ones before reading back: field names to existing Student properties (e.g. "CDP", "CGTA", "CD player" -> cgpa; "back logs", "backpacks" -> backlogs), spoken numbers to digits ("eat"/"ate" -> 8, "nine point five" -> 9.5). Look the student up with get_student_profile first, then read back the corrected version with their full name and registration number ("update Arjun Rao, 22AIML014, CGPA to 8?"). Never create a new field from a garbled word; if you can't tell which existing property is meant, ask."""


async def _emit(event_queue: Any, event: dict[str, Any]) -> None:
    if event_queue is not None:
        await event_queue.put(event)


def _tool_label(tool_name: str) -> str:
    labels = {
        "get_student_profile": "Fetching student profile...",
        "get_student_schema": "Reading student data schema...",
        "search_students": "Searching student records...",
        "list_students": "Listing student records...",
        "search_department_documents": "Searching department documents...",
        "update_student_data": "Updating student record...",
        "add_student": "Adding student record...",
        "remove_student": "Removing student record...",
        "get_audit_log": "Reading audit log...",
        "list_documents": "Listing uploaded documents...",
        "delete_department_document": "Deleting department document...",
        "search_resumes": "Searching student resumes...",  # RESUME-ADDED
    }
    return labels.get(tool_name, f"Calling {tool_name}...")


def _tool_call_to_message(tool_call: Any) -> dict[str, Any]:
    return {
        "id": tool_call.id,
        "type": "function",
        "function": {
            "name": tool_call.function.name,
            "arguments": tool_call.function.arguments,
        },
    }


def _parse_tool_result(tool_name: str, raw: str) -> dict[str, Any]:
    parsed: Any = None
    try:
        parsed = json.loads(raw)
    except Exception:
        parsed = raw

    if tool_name == "get_student_profile" and isinstance(parsed, dict):
        return {"student_context": parsed, "tool_result": raw}
    if tool_name == "update_student_data" and isinstance(parsed, dict):
        result: dict[str, Any] = {"update_result": parsed, "tool_result": raw}
        if isinstance(parsed.get("student"), dict):
            result["student_context"] = parsed["student"]
        return result
    if tool_name in {"search_students", "list_students", "get_audit_log", "list_documents"} and isinstance(parsed, list):
        return {tool_name: parsed, "tool_result": raw}
    if tool_name == "search_department_documents" and isinstance(parsed, dict):
        return {"department_documents": parsed.get("results", []), "tool_result": raw}
    if tool_name == "search_resumes" and isinstance(parsed, dict):  # RESUME-ADDED
        return {"resume_results": parsed.get("results", []), "tool_result": raw}  # RESUME-ADDED
    if tool_name == "get_student_schema" and isinstance(parsed, dict):
        return {"student_schema": parsed, "tool_result": raw}
    return {"tool_result": raw}


async def run_agent(
    *,
    query: str,
    role: str,
    reg_no: str | None,
    history: list[dict[str, str]] | None,
    profile: dict[str, Any] | None = None,
    session_id: str | None = None,
    tool_executor,
    event_queue=None,
    trace=None,
) -> dict[str, Any]:
    """
    Autonomous agent loop:
    1. Load role-filtered tool schemas from MCP.
    2. Let the model choose tools or answer directly.
    3. Feed tool results back to the model.
    4. Return the final answer and structured tool data.
    """
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is not configured.")

    from backend.core.observability import flush, new_trace, use_trace

    role_lower = normalize_role_for_agent(role)
    if trace is None:
        try:
            trace = new_trace(
                name="agent-query",
                input=query,
                user_id=reg_no or "anonymous",
                session_id=session_id,
                metadata={"role": role_lower, "model": settings.openai_chat_model},
                tags=[role_lower],
            )
        except Exception as exc:
            logger.debug("Langfuse trace creation failed in run_agent: %s", exc, exc_info=True)
            trace = None
    else:
        try:
            trace.update(
                input=query,
                metadata={
                    "role": role_lower,
                    "reg_no": reg_no,
                    "session_id": session_id,
                    "model": settings.openai_chat_model,
                },
                tags=[role_lower],
            )
        except Exception as exc:
            logger.debug("Langfuse trace update failed in run_agent: %s", exc, exc_info=True)

    def _message_snapshot() -> list[dict[str, Any]]:
        return [dict(message) for message in messages]

    def _response_usage(response: Any) -> dict[str, Any] | None:
        try:
            usage = getattr(response, "usage", None)
            if usage is None:
                return None
            if hasattr(usage, "model_dump"):
                return usage.model_dump()
            if isinstance(usage, dict):
                return dict(usage)
        except Exception as exc:
            logger.debug("Langfuse usage extraction failed: %s", exc, exc_info=True)
        return None

    def _start_generation(input_messages: list[dict[str, Any]]) -> Any | None:
        if trace is None:
            return None
        try:
            return trace.generation(
                name="llm-call",
                model=settings.openai_chat_model,
                input=input_messages,
            )
        except Exception as exc:
            logger.debug("Langfuse generation creation failed: %s", exc, exc_info=True)
            return None

    def _start_span(name: str, input_value: Any) -> Any | None:
        if trace is None:
            return None
        try:
            return trace.span(name=name, input=input_value)
        except Exception as exc:
            logger.debug("Langfuse span creation failed: %s", exc, exc_info=True)
            return None

    def _end_observation(observation: Any | None, **kwargs: Any) -> None:
        if observation is None:
            return
        try:
            observation.end(**kwargs)
        except Exception as exc:
            logger.debug("Langfuse observation end failed: %s", exc, exc_info=True)

    def _update_trace(answer: str, *, rounds_used: int, hit_limit: bool) -> None:
        if trace is None:
            return
        try:
            trace.update(
                output=answer,
                metadata={
                    "role": role_lower,
                    "reg_no": reg_no,
                    "model": settings.openai_chat_model,
                    "rounds_used": rounds_used,
                    "tool_used": tool_used,
                    "hit_limit": hit_limit,
                },
            )
        except Exception as exc:
            logger.debug("Langfuse trace final update failed: %s", exc, exc_info=True)

    def _do_flush() -> None:
        started = time.perf_counter()
        try:
            if trace is not None and callable(getattr(trace, "flush", None)):
                trace.flush()
        except Exception as exc:
            logger.debug("Langfuse trace-level flush failed: %s", exc, exc_info=True)
        try:
            flush()
        except Exception as exc:
            logger.debug("Langfuse global flush failed after agent run: %s", exc, exc_info=True)
        logger.info("Langfuse flush (background): %.2fs", time.perf_counter() - started)

    def _flush_trace() -> None:
        # Flushing is a blocking network round trip to Langfuse; doing it inline delayed every
        # answer (and stalled the event loop). Langfuse also ships from its own thread and the
        # app flushes on shutdown, so this only needs to happen eventually.
        threading.Thread(target=_do_flush, daemon=True).start()

    client = _get_openai_client()
    available_tools = await _load_available_tools(role_lower)
    tool_names = [tool["function"]["name"] for tool in available_tools]

    messages: list[dict[str, Any]] = [{
        "role": "system",
        "content": _system_prompt(role_lower, reg_no, tool_names, profile),
    }]
    history_window = max(0, int(getattr(settings, "chat_history_window", 10)))
    history_items = (history or [])[-history_window:] if history_window else []
    for item in history_items:
        item_role = str(item.get("role", "")).strip().lower()
        content = str(item.get("content", "")).strip()
        if item_role in {"user", "assistant"} and content:
            messages.append({"role": item_role, "content": content})
    messages.append({"role": "user", "content": query})

    tool_used: str | None = None
    data: dict[str, Any] = {"tool_results": []}

    await _emit(event_queue, {"type": "step", "status": "start", "label": "Thinking about your question..."})

    try:
        round_index = 0
        for round_index in range(MAX_TOOL_ROUNDS):
            generation = _start_generation(_message_snapshot())
            llm_started = time.perf_counter()
            try:
                response = await client.chat.completions.create(
                    model=settings.openai_chat_model,
                    messages=messages,
                    tools=available_tools,
                    tool_choice="auto",
                    temperature=0,
                )
            except Exception as exc:
                _end_observation(generation, output=str(exc)[:500])
                raise
            logger.info("Agent LLM round %d: %.2fs", round_index + 1, time.perf_counter() - llm_started)
            msg = response.choices[0].message
            _end_observation(generation, output=msg.content, usage=_response_usage(response))

            if round_index == 0:
                await _emit(event_queue, {"type": "step", "status": "done", "label": "Thinking about your question..."})

            tool_calls = list(msg.tool_calls or [])
            if not tool_calls:
                await _emit(event_queue, {"type": "step", "status": "start", "label": "Generating your answer..."})
                answer = msg.content or ""
                await _emit(event_queue, {"type": "step", "status": "done", "label": "Generating your answer..."})
                _update_trace(answer, rounds_used=round_index + 1, hit_limit=False)
                _flush_trace()
                return {"answer": answer, "tool_used": tool_used, "data": data}

            messages.append({
                "role": "assistant",
                "content": msg.content,
                "tool_calls": [_tool_call_to_message(tc) for tc in tool_calls],
            })

            for tool_call in tool_calls:
                tool_name = tool_call.function.name
                try:
                    tool_args = json.loads(tool_call.function.arguments or "{}")
                except Exception:
                    tool_args = {}

                tool_used = tool_name
                label = _tool_label(tool_name)
                await _emit(event_queue, {"type": "step", "status": "start", "label": label, "tool": tool_name})
                tool_span = _start_span(tool_name, tool_args)
                tool_started = time.perf_counter()
                try:
                    with use_trace(trace):
                        tool_result = await tool_executor(tool_name, tool_args)
                except Exception as exc:
                    _end_observation(tool_span, output=str(exc)[:500])
                    raise
                logger.info("Agent tool %s: %.2fs", tool_name, time.perf_counter() - tool_started)
                _end_observation(tool_span, output=str(tool_result)[:500])
                await _emit(event_queue, {"type": "step", "status": "done", "label": label, "detail": f"tool: {tool_name}"})

                parsed = _parse_tool_result(tool_name, str(tool_result))
                data.update({k: v for k, v in parsed.items() if k != "tool_result"})
                data["tool_results"].append({"tool": tool_name, "args": tool_args, "result": str(tool_result)})

                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": str(tool_result),
                })

        await _emit(event_queue, {"type": "step", "status": "start", "label": "Generating your answer..."})
        logger.warning("Agent hit MAX_TOOL_ROUNDS=%s before producing a final answer.", MAX_TOOL_ROUNDS)
        generation = _start_generation(_message_snapshot())
        try:
            final_response = await client.chat.completions.create(
                model=settings.openai_chat_model,
                messages=messages,
                temperature=0,
            )
        except Exception as exc:
            _end_observation(generation, output=str(exc)[:500])
            raise
        answer = final_response.choices[0].message.content or ""
        _end_observation(generation, output=answer, usage=_response_usage(final_response))
        await _emit(event_queue, {"type": "step", "status": "done", "label": "Generating your answer..."})
        _update_trace(answer, rounds_used=round_index + 1, hit_limit=True)
        _flush_trace()
        return {"answer": answer, "tool_used": tool_used, "data": data}
    except Exception as exc:
        _update_trace(str(exc), rounds_used=0, hit_limit=False)
        _flush_trace()
        raise

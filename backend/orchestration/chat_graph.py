from __future__ import annotations

import logging
from typing import Any

from backend.llm.brain import run_agent

logger = logging.getLogger(__name__)


async def _tool_executor(
    tool_name: str,
    args: dict[str, Any],
    *,
    uid: str | None = None,
    role: str | None = None,
    reg_no: str | None = None,
) -> str:
    """Execute an agent-selected MCP tool with RBAC at the tool boundary."""
    from mcp.types import TextContent
    from backend.mcp.server import process_tool_call

    actor_role = (role or "student").lower()
    actor_uid = uid or "internal"
    tool_args = dict(args or {})

    if actor_role == "student":
        if tool_name == "get_student_profile":
            if not reg_no:
                return "Permission denied: your student profile is not linked."
            requested = str(tool_args.get("query", "")).strip().upper()
            if requested and requested != reg_no and any(ch.isdigit() for ch in requested):
                return "Permission denied: You can only access your own academic records."
            # Tool-layer ownership enforcement: student profile lookups are forced to self.
            tool_args["query"] = reg_no
        elif tool_name not in {"search_department_documents", "list_documents", "search_resumes"}:  # RESUME-ADDED
            return "Permission denied for this tool."

    results = await process_tool_call(
        tool_name,
        tool_args,
        actor_uid=actor_uid,
        actor_role=actor_role,
    )
    texts = [item.text for item in results if isinstance(item, TextContent)]
    return "\n".join(texts)


async def run_chat_graph(
    *,
    original_message: str,
    query: str,
    history: list[dict[str, str]] | None,
    uid: str | None,
    reg_no: str | None,
    role: str | None,
    profile: dict[str, Any] | None = None,
    session_id: str | None = None,
    event_queue=None,
) -> dict[str, Any]:
    from backend.core.observability import new_trace

    actor_role = (role or "student").lower()
    if actor_role == "student" and not reg_no:
        return {
            "status": "error",
            "intent": "error",
            "answer": (
                "Your student registration number is not linked to your account. "
                "Please contact your department admin to set up your profile."
            ),
            "tool_used": None,
            "data": {},
            "answer_prompt": None,
            "error": "reg_no_not_linked",
        }

    try:
        trace = new_trace(
            name="chat-request",
            input=original_message,
            user_id=uid,
            session_id=session_id,
            metadata={"role": role, "reg_no": reg_no},
        )
    except Exception as exc:
        logger.debug("Langfuse trace creation failed in run_chat_graph: %s", exc, exc_info=True)
        trace = None

    try:
        async def execute(tool_name: str, args: dict[str, Any]) -> str:
            return await _tool_executor(tool_name, args, uid=uid, role=role, reg_no=reg_no)

        result = await run_agent(
            query=original_message or query,
            role=role or "student",
            reg_no=reg_no,
            history=history,
            profile=profile,
            session_id=session_id,
            tool_executor=execute,
            event_queue=event_queue,
            trace=trace,
        )
        return {
            "status": "answered",
            "intent": "agent",
            "answer": result.get("answer", ""),
            "tool_used": result.get("tool_used"),
            "data": result.get("data", {}),
            "answer_prompt": None,
            "error": None,
            "trace_id": getattr(trace, "id", "") or "",
        }
    except Exception as exc:
        try:
            if trace is not None:
                trace.update(output=str(exc), metadata={"error": True})
        except Exception as trace_exc:
            logger.debug("Langfuse error trace update failed: %s", trace_exc, exc_info=True)
        try:
            from backend.core.observability import flush
            flush()
        except Exception as flush_exc:
            logger.debug("Langfuse flush failed after graph error: %s", flush_exc, exc_info=True)
        logger.error("Agent error: %s", exc, exc_info=True)
        return {
            "status": "error",
            "intent": "error",
            "answer": f"I encountered an error: {exc}",
            "tool_used": None,
            "data": {},
            "answer_prompt": None,
            "error": str(exc),
            "trace_id": getattr(trace, "id", "") or "",
        }

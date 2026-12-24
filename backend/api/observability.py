from __future__ import annotations

import asyncio
import base64
import csv
import io
import logging
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Header, HTTPException, status
from fastapi.responses import StreamingResponse

from backend.auth.firebase_auth import dev_profile_from_auth_user, verify_firebase_token
from backend.core.config import settings
from backend.database.neo4j_client import db_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/observability", tags=["observability"])

_OBSERVABILITY_ROLES = {"faculty", "admin", "hod"}
_LANGFUSE_TIMEOUT_SECONDS = 12
_STATS_CACHE_TTL_SECONDS = 60
_stats_cache: tuple[float, dict[str, Any]] | None = None


def _duration_ms(started_at: float) -> int:
    return int((time.perf_counter() - started_at) * 1000)


def _role_from_profile(profile: dict[str, Any] | None, fallback: str | None = None) -> str:
    role = str((profile or {}).get("role") or fallback or "").strip().lower()
    if role == "hod":
        return "admin"
    return role or "student"


async def _require_observability_access(authorization: str | None) -> tuple[str, dict[str, Any]]:
    auth_user = verify_firebase_token(authorization)
    profile = dev_profile_from_auth_user(auth_user)
    if profile is None:
        profile = await asyncio.to_thread(db_client.get_user_profile, auth_user)
    profile = profile or {"role": auth_user.role_hint, "uid": auth_user.uid}

    role = _role_from_profile(profile, auth_user.role_hint)
    if role not in _OBSERVABILITY_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Faculty or admin role required to view observability.",
        )

    return role, profile


def _langfuse_host() -> str:
    return (settings.langfuse_host or "https://cloud.langfuse.com").rstrip("/")


def _langfuse_headers() -> dict[str, str]:
    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Langfuse is not configured.",
        )

    token = base64.b64encode(
        f"{settings.langfuse_public_key}:{settings.langfuse_secret_key}".encode("utf-8")
    ).decode("ascii")
    return {"Authorization": f"Basic {token}"}


async def _fetch_langfuse_json(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{_langfuse_host()}/api/public/{path.lstrip('/')}"
    try:
        async with httpx.AsyncClient(timeout=_LANGFUSE_TIMEOUT_SECONDS) as client:
            response = await client.get(url, headers=_langfuse_headers(), params=params or {})
    except httpx.HTTPError as exc:
        logger.warning("Langfuse API request failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not reach Langfuse.",
        ) from exc

    if response.status_code >= 400:
        logger.warning("Langfuse API returned HTTP %s for %s", response.status_code, path)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Langfuse returned an error.",
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Langfuse returned invalid JSON.",
        ) from exc

    return payload if isinstance(payload, dict) else {"data": payload}


def _extract_items(payload: Any, key: str | None = None) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    if key and isinstance(payload.get(key), list):
        return payload[key]
    if isinstance(payload.get("data"), list):
        return payload["data"]
    return []


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _timestamp_text(trace: dict[str, Any]) -> str:
    value = (
        trace.get("timestamp")
        or trace.get("startTime")
        or trace.get("createdAt")
        or trace.get("created_at")
    )
    timestamp = _parse_timestamp(value)
    return timestamp.isoformat() if timestamp else str(value or "")


def _today_utc() -> datetime.date:
    return datetime.now(timezone.utc).date()


def _is_today(timestamp_text: str) -> bool:
    timestamp = _parse_timestamp(timestamp_text)
    return bool(timestamp and timestamp.astimezone(timezone.utc).date() == _today_utc())


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _integer(value: Any) -> int:
    number = _number(value)
    return int(number) if number is not None else 0


def _latency_ms(trace: dict[str, Any]) -> int:
    raw = (
        trace.get("latencyMs")
        or trace.get("latency_ms")
        or trace.get("durationMs")
        or trace.get("duration_ms")
        or trace.get("latency")
    )
    number = _number(raw)
    if number is not None:
        return int(number * 1000) if 0 < number < 60 else int(number)

    start = _parse_timestamp(trace.get("startTime") or trace.get("timestamp"))
    end = _parse_timestamp(trace.get("endTime") or trace.get("updatedAt"))
    if start and end and end >= start:
        return int((end - start).total_seconds() * 1000)
    return 0


def _metadata(trace: dict[str, Any]) -> dict[str, Any]:
    metadata = trace.get("metadata") or {}
    return metadata if isinstance(metadata, dict) else {}


def _score_items(trace: dict[str, Any]) -> list[dict[str, Any]]:
    scores = trace.get("scores") or []
    if isinstance(scores, dict):
        scores = scores.get("data") or scores.get("scores") or list(scores.values())
    if not isinstance(scores, list):
        return []

    cleaned = []
    for score in scores:
        if not isinstance(score, dict):
            continue
        cleaned.append({
            "name": score.get("name"),
            "value": score.get("value", score.get("numericValue", score.get("stringValue"))),
        })
    return cleaned


def _has_zero_result_score(scores: list[dict[str, Any]]) -> bool:
    for score in scores:
        if score.get("name") != "rag-zero-result":
            continue
        value = score.get("value")
        if value is True or str(value).strip() == "1":
            return True
        number = _number(value)
        if number == 1.0:
            return True
    return False


def _usage_total(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    if not isinstance(value, dict):
        return 0

    for key in ("total_tokens", "totalTokens", "total", "total_units"):
        total = _integer(value.get(key))
        if total:
            return total

    total = 0
    for key, item in value.items():
        key_text = str(key).lower()
        if "cost" in key_text or "duration" in key_text or "latency" in key_text:
            continue
        if any(part in key_text for part in ("token", "input", "output", "prompt", "completion")):
            total += _integer(item)
    return total


def _trace_total_tokens(trace: dict[str, Any]) -> int:
    for key in ("totalTokens", "total_tokens"):
        total = _integer(trace.get(key))
        if total:
            return total

    total = _usage_total(trace.get("usage")) or _usage_total(trace.get("usageDetails"))
    if total:
        return total

    observations = trace.get("observations") or trace.get("generations") or []
    if not isinstance(observations, list):
        return 0

    total = 0
    for observation in observations:
        if not isinstance(observation, dict):
            continue
        obs_type = str(observation.get("type") or "").upper()
        obs_name = str(observation.get("name") or "").lower()
        if obs_type and obs_type != "GENERATION" and obs_name != "llm-call":
            continue
        total += (
            _usage_total(observation.get("usage"))
            or _usage_total(observation.get("usageDetails"))
            or _integer(observation.get("totalTokens"))
        )
    return total


def _project_id_from_trace(trace: dict[str, Any]) -> str:
    return str(trace.get("projectId") or trace.get("project_id") or "").strip()


async def _project_id_from_projects() -> str:
    try:
        payload = await _fetch_langfuse_json("projects")
    except HTTPException:
        return ""
    projects = _extract_items(payload, "projects")
    first = projects[0] if projects else {}
    return str((first or {}).get("id") or "").strip()


def _trace_url(trace_id: str, project_id: str) -> str:
    if not trace_id or not project_id:
        return ""
    return f"{_langfuse_host()}/project/{project_id}/traces/{trace_id}"


def _string_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _trace_input_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        for item in reversed(value):
            if isinstance(item, dict) and item.get("role") == "user" and item.get("content"):
                return _string_value(item.get("content"))
    if isinstance(value, dict):
        return _string_value(value.get("query") or value.get("message") or value.get("input") or value)
    return _string_value(value)


def _payload_record(payload: Any, key: str | None = None) -> dict[str, Any]:
    if isinstance(payload, dict):
        if key and isinstance(payload.get(key), dict):
            return payload[key]
        if isinstance(payload.get("data"), dict):
            return payload["data"]
        return payload
    return {}


def _usage_details(observation: dict[str, Any]) -> dict[str, Any]:
    usage = observation.get("usage") or observation.get("usageDetails") or observation.get("usage_details") or {}
    return usage if isinstance(usage, dict) else {}


def _clean_span(observation: dict[str, Any]) -> dict[str, Any]:
    usage = _usage_details(observation)
    return {
        "id": str(observation.get("id") or ""),
        "name": str(observation.get("name") or ""),
        "type": str(observation.get("type") or observation.get("asType") or observation.get("as_type") or "span").lower(),
        "input": observation.get("input"),
        "output": observation.get("output"),
        "latency": _latency_ms(observation),
        "start_time": _timestamp_text(observation),
        "model": str(observation.get("model") or ""),
        "usage": usage,
    }


def _status(trace: dict[str, Any], metadata: dict[str, Any]) -> str:
    if metadata.get("error") is True:
        return "error"
    level = str(trace.get("level") or "").lower()
    status_message = str(trace.get("statusMessage") or trace.get("status_message") or "").lower()
    if level == "error" or "error" in status_message:
        return "error"
    return "success"


def _clean_trace(trace: dict[str, Any], project_id: str) -> dict[str, Any]:
    trace_id = str(trace.get("id") or "").strip()
    metadata = _metadata(trace)
    scores = _score_items(trace)
    latency = _latency_ms(trace)
    tokens = _trace_total_tokens(trace)
    trace_project_id = _project_id_from_trace(trace) or project_id

    return {
        "id": trace_id,
        "project_id": trace_project_id,
        "trace_url": _trace_url(trace_id, trace_project_id),
        "timestamp": _timestamp_text(trace),
        "input": trace.get("input"),
        "metadata": metadata,
        "role": metadata.get("role", "unknown"),
        "model": str(metadata.get("model") or ""),
        "user_id": str(trace.get("userId") or trace.get("user_id") or metadata.get("reg_no") or "").strip(),
        "latency": latency,
        "scores": scores,
        "usage": {"total_tokens": tokens},
        "status": _status(trace, metadata),
    }


def _trace_date(trace: dict[str, Any]) -> date | None:
    timestamp = _parse_timestamp(trace.get("timestamp"))
    return timestamp.astimezone(timezone.utc).date() if timestamp else None


def _trace_query(trace: dict[str, Any]) -> str:
    return _trace_input_value(trace.get("input")).strip()


def _trace_tags(trace: dict[str, Any]) -> list[str]:
    raw_tags = trace.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [raw_tags]
    if not isinstance(raw_tags, list):
        return []
    return [str(tag).strip().lower() for tag in raw_tags if str(tag).strip()]


def _trace_type_from_tags(tags: list[str]) -> str:
    if "rag" in tags:
        return "rag"
    if "admin" in tags:
        return "admin"
    return "chat"


def _trace_tool_name(trace: dict[str, Any], scores: list[dict[str, Any]]) -> str:
    metadata = _metadata(trace)
    metadata_tool = str(metadata.get("tool_used") or "").strip()
    if metadata_tool:
        return metadata_tool
    name = str(trace.get("name") or "").strip()
    known_markers = (
        "search_department_documents",
        "search_resumes",
        "get_student_profile",
        "search_students",
        "update_student_data",
        "delete_department_document",
        "list_documents",
    )
    lowered = name.lower()
    for marker in known_markers:
        if marker in lowered:
            return marker
    if scores:
        return str(scores[0].get("name") or "").strip()
    return name


def _public_trace_row(trace: dict[str, Any]) -> dict[str, Any]:
    scores = _score_items(trace)
    tags = _trace_tags(trace)
    input_text = _trace_input_value(trace.get("input"))
    return {
        "id": str(trace.get("id") or ""),
        "name": str(trace.get("name") or ""),
        "input": input_text[:120],
        "full_input": input_text,
        "userId": str(trace.get("userId") or trace.get("user_id") or ""),
        "latency": _latency_ms(trace),
        "timestamp": _timestamp_text(trace),
        "tags": tags,
        "scores": scores,
        "type": _trace_type_from_tags(tags),
        "tool_used": _trace_tool_name(trace, scores),
        "status": _status(trace, _metadata(trace)),
        "metadata": _metadata(trace),
    }


def _audit_rows_from_firestore() -> list[dict[str, Any]]:
    from backend.core.firebase_app import get_firestore_client
    db = get_firestore_client()
    docs = (
        db.collection("audit_logs")
        .order_by("timestamp", direction="DESCENDING")
        .limit(100)
        .stream()
    )
    audit = []
    for doc in docs:
        data = doc.to_dict() or {}
        audit.append({
            "action": data.get("action", ""),
            "faculty_uid": data.get("faculty_uid", ""),
            "faculty_name": data.get("faculty_name", ""),
            "filename": data.get("filename") or data.get("student_reg_no") or "",
            "role": data.get("role") or data.get("actor_role") or "faculty",
            "status": data.get("status") or "success",
            "timestamp": data.get("timestamp", ""),
        })
    return audit


def _normalized_role(value: Any) -> str:
    role = str(value or "").strip().lower()
    if role == "student":
        return "student"
    if role in {"faculty", "hod", "admin"}:
        return "faculty"
    return "unknown"


def _latency_trend(traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    today = _today_utc()
    buckets: dict[date, list[int]] = {today - timedelta(days=offset): [] for offset in range(6, -1, -1)}
    for trace in traces:
        trace_day = _trace_date(trace)
        if trace_day in buckets:
            buckets[trace_day].append(_integer(trace.get("latency")))
    return [
        {
            "date": day.isoformat(),
            "avg_latency_ms": int(sum(values) / len(values)) if values else 0,
            "count": len(values),
        }
        for day, values in buckets.items()
    ]


def _top_queries(today_traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    display_text: dict[str, str] = {}
    for trace in today_traces:
        query = _trace_query(trace)
        if not query:
            continue
        key = " ".join(query.lower().split())
        counts[key] += 1
        display_text.setdefault(key, query)
    return [
        {"query": display_text[key], "count": count}
        for key, count in counts.most_common(5)
    ]


def _build_payload(raw_traces: list[Any], project_id: str) -> dict[str, Any]:
    traces = [
        _clean_trace(trace, project_id)
        for trace in raw_traces
        if isinstance(trace, dict) and trace.get("id")
    ]

    project_id = project_id or next((trace.get("project_id") for trace in traces if trace.get("project_id")), "")
    for trace in traces:
        if not trace.get("trace_url") and project_id:
            trace["project_id"] = project_id
            trace["trace_url"] = _trace_url(trace["id"], project_id)

    today_traces = [trace for trace in traces if _is_today(trace.get("timestamp", ""))]
    total_today = len(today_traces)
    errors_today = sum(1 for trace in today_traces if trace.get("status") == "error")
    avg_latency_ms = int(
        sum(trace.get("latency", 0) for trace in today_traces) / total_today
    ) if total_today else 0
    role_breakdown = {"student": 0, "faculty": 0, "unknown": 0}
    for trace in traces:
        role_breakdown[_normalized_role(trace.get("role") or (trace.get("metadata") or {}).get("role"))] += 1
    zero_result_count = sum(1 for trace in today_traces if _has_zero_result_score(trace.get("scores", [])))
    total_tokens_today = sum(
        _integer((trace.get("usage") or {}).get("total_tokens", 0))
        for trace in today_traces
    )

    tool_counts: dict[str, int] = defaultdict(int)
    users: dict[str, dict[str, Any]] = {}
    for trace in traces:
        metadata = trace.get("metadata") or {}
        tool_used = str(metadata.get("tool_used") or "").strip()
        if tool_used:
            tool_counts[tool_used] += 1

        reg_no = str(metadata.get("reg_no") or trace.get("user_id") or "unknown").strip() or "unknown"
        user_role = _normalized_role(metadata.get("role") or trace.get("role"))
        user_stats = users.setdefault(reg_no, {"role": user_role, "total_tokens": 0, "trace_count": 0, "latencies": []})
        if user_stats.get("role") == "unknown" and user_role != "unknown":
            user_stats["role"] = user_role
        user_stats["total_tokens"] += _integer((trace.get("usage") or {}).get("total_tokens", 0))
        user_stats["trace_count"] += 1
        if trace.get("latency"):
            user_stats["latencies"].append(trace["latency"])

    top_users = []
    for reg_no, values in users.items():
        latencies = values["latencies"]
        top_users.append({
            "reg_no": reg_no,
            "role": values.get("role", "unknown"),
            "total_tokens": values["total_tokens"],
            "trace_count": values["trace_count"],
            "avg_latency_ms": int(sum(latencies) / len(latencies)) if latencies else 0,
        })
    top_users.sort(key=lambda item: item["trace_count"], reverse=True)

    return {
        "traces": traces,
        "summary": {
            "total_today": total_today,
            "avg_latency_ms": avg_latency_ms,
            "zero_result_count": zero_result_count,
            "total_tokens_today": total_tokens_today,
            "error_rate_today": round(errors_today / total_today, 4) if total_today else 0.0,
            "active_users_today": len({str((trace.get("metadata") or {}).get("reg_no") or trace.get("user_id") or "").strip() for trace in today_traces if str((trace.get("metadata") or {}).get("reg_no") or trace.get("user_id") or "").strip()}),
        },
        "latency_trend": _latency_trend(traces),
        "role_breakdown": role_breakdown,
        "error_rate_today": round(errors_today / total_today, 4) if total_today else 0.0,
        "top_queries": _top_queries(today_traces),
        "tool_counts": dict(tool_counts),
        "top_users": top_users[:10],
        "project_id": project_id,
        "langfuse_host": _langfuse_host(),
    }


@router.get("/stats")
async def observability_stats(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    global _stats_cache

    started_at = time.perf_counter()
    await _require_observability_access(authorization)

    now = time.monotonic()
    if _stats_cache is not None and now - _stats_cache[0] < _STATS_CACHE_TTL_SECONDS:
        cached_payload = dict(_stats_cache[1])
        cached_payload["duration_ms"] = _duration_ms(started_at)
        return cached_payload

    traces_payload = await _fetch_langfuse_json("traces", {"limit": 100, "page": 1})
    raw_traces = _extract_items(traces_payload, "traces")
    project_id = next(
        (_project_id_from_trace(trace) for trace in raw_traces if isinstance(trace, dict) and _project_id_from_trace(trace)),
        "",
    )
    if not project_id:
        project_id = await _project_id_from_projects()

    payload = _build_payload(raw_traces, project_id)
    payload["duration_ms"] = _duration_ms(started_at)
    _stats_cache = (time.monotonic(), dict(payload))
    return payload


@router.get("/trace/{trace_id}")
async def observability_trace_detail(
    trace_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    await _require_observability_access(authorization)

    trace_payload, observations_payload = await asyncio.gather(
        _fetch_langfuse_json(f"traces/{trace_id}"),
        _fetch_langfuse_json("observations", {"traceId": trace_id, "limit": 50}),
    )

    trace = _payload_record(trace_payload, "trace")
    observations = _extract_items(observations_payload, "observations")
    try:
        scores_data = await _fetch_langfuse_json("scores", {"traceId": trace_id, "limit": 50})
    except Exception as exc:
        logger.debug("Langfuse trace scores fetch failed: %s", exc, exc_info=True)
        scores_data = {}
    raw_scores = (scores_data or {}).get("data", [])
    cleaned_scores = [
        {
            "name": score.get("name"),
            "value": score.get("value") or score.get("numericValue"),
            "comment": score.get("comment", ""),
        }
        for score in raw_scores
        if isinstance(score, dict)
    ]
    project_id = _project_id_from_trace(trace)
    if not project_id:
        project_id = await _project_id_from_projects()

    metadata = _metadata(trace)
    clean_trace = {
        "id": str(trace.get("id") or trace_id),
        "timestamp": _timestamp_text(trace),
        "input": _trace_input_value(trace.get("input")),
        "output": _string_value(trace.get("output")),
        "latency": _latency_ms(trace),
        "status": _status(trace, metadata),
        "metadata": metadata,
        "role": metadata.get("role", "unknown"),
        "model": str(metadata.get("model") or ""),
        "usage": {"total_tokens": _trace_total_tokens(trace)},
        "scores": cleaned_scores,
        "trace_url": _trace_url(str(trace.get("id") or trace_id), project_id),
    }
    spans = [
        _clean_span(observation)
        for observation in observations
        if isinstance(observation, dict)
    ]

    return {"trace": clean_trace, "spans": spans}


@router.get("/traces")
async def observability_traces(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    await _require_observability_access(authorization)
    payload = await _fetch_langfuse_json(
        "traces",
        {"limit": 50, "orderBy": "timestamp", "order": "DESC"},
    )
    raw_traces = _extract_items(payload, "traces")
    traces = [
        _public_trace_row(trace)
        for trace in raw_traces
        if isinstance(trace, dict) and trace.get("id")
    ]
    return {"traces": traces, "total": len(traces)}


@router.get("/audit")
async def observability_audit(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    await _require_observability_access(authorization)
    try:
        audit = await asyncio.to_thread(_audit_rows_from_firestore)
    except Exception as exc:
        logger.warning("Audit log fetch failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not load audit log.",
        ) from exc
    return {"audit": audit}


@router.get("/export")
async def observability_export(authorization: str | None = Header(default=None)) -> StreamingResponse:
    await _require_observability_access(authorization)

    traces_payload = await _fetch_langfuse_json("traces", {"limit": 100, "page": 1})
    raw_traces = _extract_items(traces_payload, "traces")
    project_id = next(
        (_project_id_from_trace(trace) for trace in raw_traces if isinstance(trace, dict) and _project_id_from_trace(trace)),
        "",
    )
    traces = [
        _clean_trace(trace, project_id)
        for trace in raw_traces
        if isinstance(trace, dict) and trace.get("id")
    ]

    buffer = io.StringIO()
    fieldnames = ["id", "timestamp", "role", "query", "tool_used", "latency_ms", "tokens", "status"]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for trace in traces:
        metadata = trace.get("metadata") or {}
        writer.writerow({
            "id": trace.get("id", ""),
            "timestamp": trace.get("timestamp", ""),
            "role": trace.get("role") or metadata.get("role") or "unknown",
            "query": _trace_query(trace),
            "tool_used": metadata.get("tool_used", ""),
            "latency_ms": trace.get("latency", 0),
            "tokens": _integer((trace.get("usage") or {}).get("total_tokens", 0)),
            "status": trace.get("status", ""),
        })

    headers = {"Content-Disposition": 'attachment; filename="traces.csv"'}
    return StreamingResponse(iter([buffer.getvalue()]), media_type="text/csv", headers=headers)

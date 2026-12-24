from datetime import datetime, timezone
import logging

from backend.core.firebase_app import get_firestore_client

logger = logging.getLogger(__name__)

def log_action(actor_uid: str, role: str, action: str, target: str, fields: dict | None, result: str) -> None:
    """Logs an administrative action (update/add/remove/upload) to file or Firestore."""
    now = datetime.now(timezone.utc).isoformat()
    # The dashboard and get_audit_log order by "timestamp" and read the faculty_uid,
    # student_reg_no and status fields.
    entry = {
        "faculty_uid": actor_uid,
        "student_reg_no": target,
        "status": result,
        "timestamp": now,
        "actor_uid": actor_uid,
        "role": role,
        "action": action,
        "target": target,
        "fields": fields,
        "result": result,
        "created_at": now,
    }
    
    try:
        db = get_firestore_client()
        db.collection("audit_logs").add(entry)
    except Exception as e:
        # Audit log failure should ideally alert someone, but we silently proceed for now.
        logger.warning("Failed to write audit log to Firestore: %s", e)

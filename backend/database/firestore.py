from datetime import datetime, timezone
from typing import Any

from backend.auth.firebase_auth import AuthUser
from backend.core.firebase_app import get_firestore_client


class DatabaseClient:
    def __init__(self) -> None:
        self._firestore_client = None

    def _get_firestore(self):
        if self._firestore_client is not None:
            return self._firestore_client

        self._firestore_client = get_firestore_client()
        return self._firestore_client

    def get_user_profile(self, auth_user: AuthUser) -> dict[str, Any] | None:
        if auth_user.role_hint == "student" and auth_user.reg_no_hint:
            return {
                "uid": auth_user.uid,
                "role": "student",
                "reg_no": auth_user.reg_no_hint,
                "email": auth_user.email,
            }

        if auth_user.role_hint in {"faculty", "hod"} and auth_user.faculty_id_hint:
            return {
                "uid": auth_user.uid,
                "role": auth_user.role_hint,
                "faculty_id": auth_user.faculty_id_hint,
                "email": auth_user.email,
            }

        db = self._get_firestore()
        snapshot = db.collection("users").document(auth_user.uid).get()
        if not snapshot.exists:
            return None

        profile = snapshot.to_dict()
        profile["uid"] = auth_user.uid
        return profile

    def get_student_data(self, reg_no: str) -> dict[str, Any] | None:
        reg_no = reg_no.strip().upper()

        db = self._get_firestore()
        snapshot = db.collection("students").document(reg_no).get()
        if not snapshot.exists:
            return None
        return snapshot.to_dict()

    def update_student_data(self, reg_no: str, fields: dict[str, Any]) -> bool:
        reg_no = reg_no.strip().upper()
        if not fields:
            return False

        db = self._get_firestore()
        doc_ref = db.collection("students").document(reg_no)
        if not doc_ref.get().exists:
            return False
            
        doc_ref.update(fields)
        return True

    def add_student(self, data: dict[str, Any]) -> bool:
        reg_no = data.get("reg_no", "").strip().upper()
        if not reg_no:
            return False

        db = self._get_firestore()
        doc_ref = db.collection("students").document(reg_no)
        if doc_ref.get().exists:
            return False # already exists
            
        doc_ref.set(data)
        return True

    def remove_student(self, reg_no: str) -> bool:
        reg_no = reg_no.strip().upper()

        db = self._get_firestore()
        doc_ref = db.collection("students").document(reg_no)
        if not doc_ref.get().exists:
            return False
            
        doc_ref.delete()
        return True

    def list_all_students(self) -> list[dict[str, Any]]:
        db = self._get_firestore()
        docs = db.collection("students").stream()
        return [doc.to_dict() for doc in docs]

    def get_faculty_students(self, faculty_id: str) -> list[dict]:
        db = self._get_firestore()
        docs = db.collection("students").where("faculty_id", "==", faculty_id).stream()
        return [doc.to_dict() for doc in docs]

    def get_all_students(self) -> list[dict]:
        db = self._get_firestore()
        docs = db.collection("students").stream()
        return [doc.to_dict() for doc in docs]

    def log_chat(self, entry: dict[str, Any]) -> None:
        entry = dict(entry)
        entry["created_at"] = datetime.now(timezone.utc).isoformat()

        db = self._get_firestore()
        db.collection("chat_logs").add(entry)

    def get_chat_sessions(self, uid: str) -> list[dict[str, Any]]:
        db = self._get_firestore()
        # Fetching sessions sub-collection for a user
        docs = db.collection("user_chats").document(uid).collection("sessions").order_by("updated_at", direction="DESCENDING").stream()
        return [{"id": doc.id, **doc.to_dict()} for doc in docs]

    def get_chat_session_history(self, uid: str, session_id: str) -> list[dict[str, Any]]:
        db = self._get_firestore()
        doc = db.collection("user_chats").document(uid).collection("sessions").document(session_id).get()
        if not doc.exists:
            return []
        return doc.to_dict().get("messages", [])

    def save_chat_turn(self, uid: str, session_id: str, message: str, answer: str, intent: str = None, tool_used: str = None) -> None:
        from firebase_admin import firestore
        db = self._get_firestore()
        doc_ref = db.collection("user_chats").document(uid).collection("sessions").document(session_id)
        
        # Consistent with frontend message structure + metadata
        now = datetime.now(timezone.utc).timestamp()
        chat_turn = {
            "query": message,
            "answer": answer,
            "intent": intent,
            "tool_used": tool_used,
            "timestamp": now
        }
        
        doc = doc_ref.get()
        update_data = {"updated_at": now}
        
        if not doc.exists:
            # Set initial title and creation time
            update_data["title"] = message[:40] + ("..." if len(message) > 40 else "")
            update_data["created_at"] = now
            doc_ref.set(update_data)
        else:
            doc_ref.update(update_data)
            
        doc_ref.update({
            "messages": firestore.ArrayUnion([chat_turn])
        })

db_client = DatabaseClient()

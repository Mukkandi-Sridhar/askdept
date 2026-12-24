import os
from pathlib import Path

from dotenv import load_dotenv


load_dotenv(encoding="utf-8-sig", override=True)

BACKEND_DIR = Path(__file__).resolve().parent.parent
BASE_DIR = BACKEND_DIR.parent


class Settings:
    app_name = os.getenv("APP_NAME") or "AskDept"
    college_name = os.getenv("COLLEGE_NAME") or "Example Institute of Technology"
    college_short_name = os.getenv("COLLEGE_SHORT_NAME") or "EIT"
    department_name = os.getenv("DEPARTMENT_NAME") or "CSE"
    email_domain = os.getenv("EMAIL_DOMAIN") or "example.edu"
    logo_url = os.getenv("LOGO_URL") or "/frontend/assets/logo.svg"

    auth_mode = os.getenv("AUTH_MODE", "firebase").lower()
    # data_backend removed - runtime student data is read from Neo4j.

    firebase_service_account_path = (
        os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH")
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        or ""
    )
    firebase_project_id = os.getenv("FIREBASE_PROJECT_ID", "")
    # Web app config, sent to the browser. These identify the project and are not secrets.
    firebase_web_config = {
        "apiKey": os.getenv("FIREBASE_WEB_API_KEY", ""),
        "authDomain": os.getenv("FIREBASE_AUTH_DOMAIN") or f"{firebase_project_id}.firebaseapp.com",
        "projectId": firebase_project_id,
        "appId": os.getenv("FIREBASE_WEB_APP_ID", ""),
        "measurementId": os.getenv("FIREBASE_MEASUREMENT_ID", ""),
    }
    chat_requests_per_minute = int(os.getenv("CHAT_REQUESTS_PER_MINUTE", "20"))
    max_upload_bytes = int(os.getenv("MAX_UPLOAD_MB", "25")) * 1024 * 1024

    # csv_path removed - all student data is read from Neo4j at runtime.
    local_log_path = Path(os.getenv("LOCAL_LOG_PATH", BASE_DIR / "logs" / "chat_logs.jsonl"))

    chroma_dir = Path(os.getenv("CHROMA_DIR", BASE_DIR / "storage" / "chroma"))
    upload_dir = Path(os.getenv("UPLOAD_DIR", BASE_DIR / "storage" / "uploads"))
    
    # Session Management
    chat_history_window = int(os.getenv("CHAT_HISTORY_WINDOW", "10"))
    alert_timeout_seconds = float(os.getenv("ALERT_TIMEOUT_SECONDS", "8"))

    student_tool_timeout_seconds = float(os.getenv("STUDENT_TOOL_TIMEOUT_SECONDS", "3"))
    rag_tool_timeout_seconds = float(os.getenv("RAG_TOOL_TIMEOUT_SECONDS", "8"))

    # Neo4j Settings
    NEO4J_URI = os.getenv("NEO4J_URI")
    NEO4J_USERNAME = os.getenv("NEO4J_USERNAME")
    NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")

    openai_api_key = os.getenv("OPENAI_API_KEY", "")
    openai_embedding_model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    openai_chat_model = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")

    langfuse_public_key = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    langfuse_secret_key = os.getenv("LANGFUSE_SECRET_KEY", "")
    langfuse_host = os.getenv("LANGFUSE_HOST") or os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

    # Faculty tools feature flag
    enable_faculty_tools = os.getenv("ENABLE_FACULTY_TOOLS", "true").lower() == "true"

    # Alexa skill (Echo Show voice front-end). Requests from any other skill ID are rejected.
    alexa_skill_id = os.getenv("ALEXA_SKILL_ID", "").strip()
    alexa_faculty_id = os.getenv("ALEXA_FACULTY_ID", "alexa_demo_faculty").strip()
    alexa_faculty_name = os.getenv("ALEXA_FACULTY_NAME", "Faculty").strip()
    # Alexa drops the request ~8s after sending it (incl. tunnel + network), so answers slower than this are delivered on a follow-up.
    alexa_answer_wait_seconds = float(os.getenv("ALEXA_ANSWER_WAIT_SECONDS", "5.5"))
    # Optional Amazon voice for Alexa replies (e.g. "Aditi" or "Raveena" for Indian English); empty = Alexa's own voice.
    alexa_voice = os.getenv("ALEXA_VOICE", "").strip()


settings = Settings()

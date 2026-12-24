"""Keep the tests offline: no .env, no Neo4j, no Firebase, no OpenAI, no model download."""

import os
import sys
from pathlib import Path

import dotenv
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The backend reads .env with override=True, so blank the variables and disable the loader
# before anything from the backend is imported.
dotenv.load_dotenv = lambda *args, **kwargs: False
for name in (
    "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "OPENAI_API_KEY",
    "FIREBASE_SERVICE_ACCOUNT_PATH", "GOOGLE_APPLICATION_CREDENTIALS", "FIREBASE_PROJECT_ID",
    "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY",
):
    os.environ[name] = ""
os.environ["ALEXA_SKILL_ID"] = "amzn1.ask.skill.test"
sys.modules["sentence_transformers"] = None  # skips the reranker

from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402


@pytest.fixture
def client():
    # Not used as a context manager, so the startup warm-up calls don't run.
    return TestClient(app)


@pytest.fixture(autouse=True)
def audit_log(monkeypatch):
    """Collect audit entries instead of writing them to Firestore."""
    entries = []
    record = lambda *args: entries.append(args)  # noqa: E731
    monkeypatch.setattr("backend.mcp.server.log_action", record)
    monkeypatch.setattr("backend.api.admin.log_action", record)
    monkeypatch.setattr("backend.api.chat._do_log", lambda entry: None)
    return entries

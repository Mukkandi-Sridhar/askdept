import asyncio
import json
from pathlib import Path

from backend.api import alexa
from backend.api.alexa_model import build_interaction_model


def test_unsigned_requests_are_rejected(client):
    assert client.post("/alexa", json={"request": {"type": "LaunchRequest"}}).status_code == 400


def test_carrier_word_is_put_back(monkeypatch):
    asked = []

    async def fake_agent(question, history, session_id):
        asked.append(question)
        return "Three students know Python."

    monkeypatch.setattr(alexa, "_ask_agent", fake_agent)
    intent = {"name": "Q_who", "slots": {"query": {"value": "knows python"}}}
    response = asyncio.run(alexa._dispatch({
        "session": {"sessionId": "test"},
        "request": {"type": "IntentRequest", "intent": intent},
    }))
    assert asked == ["who knows python"]
    assert "Three students know Python." in json.dumps(response)


def test_committed_model_matches_the_code():
    path = Path(__file__).resolve().parent.parent / "alexa" / "interaction_model.json"
    assert json.loads(path.read_text()) == build_interaction_model()

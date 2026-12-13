"""Simulate an Echo Show conversation against the Alexa handler, without an Echo or a tunnel.

Runs the same code path as POST /alexa (intent dispatch, session memory, LLM agent, 5.5 s
hand-off), skipping only Amazon's signature check. Needs .env and Neo4j, like the backend.

    .venv/bin/python scripts/alexa_smoke_test.py
    .venv/bin/python scripts/alexa_smoke_test.py "who knows python" "top 3 students by CGPA"

The default script ends with a record-update request answered "no", so it never changes data.
"""

import asyncio
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.api import alexa  # noqa: E402
from backend.api.alexa_model import CARRIERS, _intent_name  # noqa: E402

SESSION_ID = "amzn1.echo-api.session.SMOKETEST"
CARRIER_WORDS = sorted((carrier for carrier, _ in CARRIERS), key=len, reverse=True)

DEFAULT_QUESTIONS = [
    "who heads the AI and ML department",
    "what are his achievements",
    "top 5 students by CGPA",
    "who knows python",
    "how many students have backlogs",
]


def _envelope(request: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": "1.0",
        "session": {"sessionId": SESSION_ID, "new": False, "application": {"applicationId": "smoke-test"}},
        "context": {"System": {
            "apiEndpoint": "https://invalid.local",  # progressive responses fail quietly
            "apiAccessToken": "smoke-test",
            "device": {"supportedInterfaces": {"Alexa.Presentation.APL": {}}},
        }},
        "request": {"requestId": "smoke-test", "timestamp": "", **request},
    }


def _intent(name: str) -> dict[str, Any]:
    return {"type": "IntentRequest", "intent": {"name": name}}


def _utterance(text: str) -> dict[str, Any]:
    """Route text the way Alexa would: the matching carrier intent, with the rest in the query slot."""
    lowered = text.lower()
    for carrier in CARRIER_WORDS:
        if lowered.startswith(carrier + " "):
            return {"type": "IntentRequest", "intent": {
                "name": _intent_name(carrier),
                "slots": {"query": {"name": "query", "value": text[len(carrier) + 1:]}},
            }}
    return _intent("AMAZON.FallbackIntent")


def _spoken(response: dict[str, Any]) -> str:
    speech = response.get("response", {}).get("outputSpeech", {})
    text = speech.get("text") or speech.get("ssml") or ""
    return re.sub(r"<[^>]+>", "", text).strip() or "(silence)"


async def _turn(label: str, request: dict[str, Any]) -> str:
    started = time.monotonic()
    response = await alexa._dispatch(_envelope(request))
    elapsed = time.monotonic() - started
    ended = " ended" if response.get("response", {}).get("shouldEndSession") else ""
    spoken = _spoken(response)
    print(f"\nYOU:   {label}\nALEXA: [{elapsed:.1f}s{ended}] {spoken}", flush=True)
    return spoken


async def _ask(text: str) -> None:
    spoken = await _turn(text, _utterance(text))
    if spoken == alexa.STILL_WORKING:
        await _turn("what did you find", _utterance("what did you find"))


async def main(questions: list[str]) -> None:
    await _turn("Alexa, open Department Assistant", {"type": "LaunchRequest"})
    for question in questions:
        await _ask(question)
    if questions is DEFAULT_QUESTIONS:
        await _turn("help", _intent("AMAZON.HelpIntent"))
        await _ask("update Arjun's attendance to 85")
        await _turn("no", _intent("AMAZON.NoIntent"))
    await _turn("stop", _intent("AMAZON.StopIntent"))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or DEFAULT_QUESTIONS))

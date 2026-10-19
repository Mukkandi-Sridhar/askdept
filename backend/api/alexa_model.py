"""Alexa interaction model: single source for the console JSON and the endpoint's intent handling.

Regenerate the file pasted into the Alexa console's JSON Editor with:
    python -m backend.api.alexa_model > alexa/interaction_model.json

Goal: every utterance reaches the LLM verbatim. Alexa only forwards text captured in a slot, and
it strips the carrier words around {query} ("who has X" arrives as "has X"). So each carrier is
its own intent and the endpoint glues the carrier back on. With ~100 carriers, AMAZON.FallbackIntent
only receives speech that matches none of them.
"""

import json
import re

INVOCATION_NAME = "department assistant"

# (spoken carrier, prefix rebuilt into the question). Order doesn't matter; carriers must be unique.
CARRIERS: list[tuple[str, str]] = [
    # question words
    ("who", "who"), ("who's", "who is"), ("what", "what"), ("what's", "what is"),
    ("which", "which"), ("whose", "whose"), ("how", "how"), ("when", "when"),
    ("where", "where"), ("why", "why"), ("is", "is"), ("are", "are"), ("was", "was"),
    ("were", "were"), ("do", "do"), ("does", "does"), ("did", "did"), ("can", "can"),
    ("could", "could"), ("will", "will"), ("would", "would"), ("should", "should"),
    ("has", "has"), ("have", "have"),
    # commands, including data changes
    ("tell", "tell"), ("tell me", "tell me"), ("tell me about", "tell me about"),
    ("tell about", "tell about"), ("show", "show"), ("show me", "show me"), ("list", "list"),
    ("give", "give"), ("give me", "give me"), ("find", "find"), ("get", "get"),
    ("count", "count"), ("name", "name"), ("compare", "compare"), ("explain", "explain"),
    ("describe", "describe"), ("search", "search"), ("search for", "search for"),
    ("look up", "look up"), ("check", "check"), ("display", "display"), ("update", "update"),
    ("set", "set"), ("change", "change"), ("add", "add"), ("remove", "remove"),
    ("delete", "delete"), ("mark", "mark"), ("increase", "increase"), ("decrease", "decrease"),
    # conversational starters
    ("i", "i"), ("i want", "i want"), ("i want to know", "i want to know"), ("i need", "i need"),
    ("i need to know", "i need to know"), ("need", "need"), ("need to know", "need to know"),
    ("know", "know"), ("about", "about"), ("ask", "ask"), ("question", "question"),
    ("please", "please"), ("please tell me", "please tell me"), ("could you", "could you"),
    ("can you", "can you"), ("let me know", "let me know"),
    ("information about", "information about"), ("details of", "details of"),
    ("details about", "details about"), ("and", "and"), ("also", "also"), ("now", "now"),
    ("okay", "okay"), ("then", "then"), ("so", "so"), ("hey", "hey"), ("the", "the"),
    ("a", "a"), ("my", "my"), ("his", "his"), ("her", "her"), ("their", "their"),
    ("student", "student"), ("students", "students"), ("faculty", "faculty"),
    ("department", "department"), ("any", "any"), ("all", "all"), ("top", "top"),
    ("best", "best"), ("highest", "highest"), ("lowest", "lowest"), ("average", "average"),
    ("total", "total"), ("number of", "number of"), ("read", "read"),
]
# Words people use to answer a confirmation question, on top of Alexa's built-in yes/no.
CONFIRM_SAMPLES = ["proceed", "go ahead", "confirm", "confirmed", "do it", "yes please", "yes proceed", "yes go ahead", "correct", "that's right"]
DECLINE_SAMPLES = ["no thanks", "don't do it", "do not proceed", "that's wrong", "not correct"]

# There is deliberately no slotless "what did you find" intent: Alexa routed a bare "yes" to it.
# Those phrases arrive through the carrier intents above ("what did you find" -> Q_what) and the
# endpoint recognizes them from the rebuilt text.


def _intent_name(carrier: str) -> str:
    return "Q_" + re.sub(r"[^a-z]+", "_", carrier.replace("'", "")).strip("_")


QUESTION_INTENT_PREFIXES: dict[str, str] = {_intent_name(carrier): prefix for carrier, prefix in CARRIERS}


def build_interaction_model() -> dict:
    query_slot = [{"name": "query", "type": "AMAZON.SearchQuery"}]
    intents = [
        {"name": _intent_name(carrier), "slots": query_slot, "samples": [f"{carrier} {{query}}"]}
        for carrier, _prefix in CARRIERS
    ]
    intents += [
        {"name": "AMAZON.YesIntent", "samples": CONFIRM_SAMPLES},
        {"name": "AMAZON.NoIntent", "samples": DECLINE_SAMPLES},
    ]
    intents += [
        {"name": name, "samples": []}
        for name in (
            "AMAZON.RepeatIntent",
            "AMAZON.HelpIntent",
            "AMAZON.StopIntent",
            "AMAZON.CancelIntent",
            "AMAZON.NavigateHomeIntent",
            # Catches speech that matches nothing above (e.g. a misheard "yes"); without it Alexa
            # dropped the utterance outright. The endpoint hands it to the LLM as "words not captured".
            "AMAZON.FallbackIntent",
        )
    ]
    return {"interactionModel": {"languageModel": {"invocationName": INVOCATION_NAME, "intents": intents, "types": []}}}


if __name__ == "__main__":
    print(json.dumps(build_interaction_model(), indent=2))

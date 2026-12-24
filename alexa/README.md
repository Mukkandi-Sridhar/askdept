# Alexa skill

This lets people talk to the department assistant through an Echo Show (or any Echo, without the screen card). Say "Alexa, open Department Assistant", then ask:

- "Who heads the department?"
- "Top five students by CGPA"
- "Who knows Python?"
- "Update Arjun's attendance to 85"

Most answers take two to five seconds.

## What happens to a question

1. Alexa turns the speech into text and sends a signed request to `POST /alexa`.
2. The endpoint checks Amazon's signature, the timestamp and the skill ID. Anything else is rejected.
3. It rebuilds the full question (see below) and tells Alexa to say "Let me check that."
4. A document search starts right away, alongside the first model call, to save time.
5. The same agent used by the web chat picks its tools and writes the answer.
6. The answer is spoken, and shown as a card if the device has a screen.

The session keeps the last six turns, so "What does he teach?" works after "Who is the HOD?".

## Working around Alexa's limits

**Alexa only accepts phrases you listed in advance.** An `AMAZON.SearchQuery` slot can hold free text, but it needs a fixed word next to it. So there are about 100 intents, one for each way a question might start ("who", "tell me about", "update"). Alexa drops that word, and the endpoint puts it back before asking the agent. `AMAZON.FallbackIntent` catches the rest.

**Alexa hangs up after about eight seconds.** Connections to OpenAI are kept open and the models are loaded at startup. If an answer still isn't ready after 5.5 seconds, the skill asks the user to say "what did you find" and reads it out then.

**Speech recognition gets words wrong.** "CGPA" often arrives as "CD player". The prompt lists the common mistakes, and student names are matched by similarity rather than exact spelling.

**A misheard command could change the wrong record.** The server holds every change, the assistant reads back the student, field and new value, and nothing is written unless the next thing it hears is "yes". Every change goes to the audit log.

## Setup

You need the backend working first ([main README](../README.md)), `cloudflared`, and an Amazon developer account.

1. In the [Alexa developer console](https://developer.amazon.com/alexa/console/ask), create a skill with the Custom model and choose to host the backend yourself.
2. Open the JSON Editor, paste in [interaction_model.json](interaction_model.json), and build the model.
3. For the Echo Show card, turn on Alexa Presentation Language under Interfaces, then build again.
4. Copy the skill ID into `.env`:

```
ALEXA_SKILL_ID=amzn1.ask.skill.xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
```

5. Start the backend and a public tunnel (macOS):

```bash
./start_expo.sh
```

6. The script prints an address ending in `/alexa`. In the console, go to Build, then Endpoint, choose HTTPS and paste it in. For the certificate, pick "My development endpoint is a sub-domain of a domain that has a wildcard certificate from a certificate authority".

The address changes every time the script starts, so step 6 has to be repeated. For anything permanent, host the backend on a fixed HTTPS address.

The skill answers with faculty access, and it can't tell who is speaking. Don't leave the device unattended with real data behind it.

## Testing without an Echo

```bash
python scripts/alexa_smoke_test.py
python scripts/alexa_smoke_test.py "who knows python" "top 3 students by CGPA"
```

This goes through the same code as a real request, apart from the signature check, and prints the time each answer took. The default questions never change data.

## Changing the phrases

Edit [backend/api/alexa_model.py](../backend/api/alexa_model.py), regenerate the model, and paste it into the console again:

```bash
python -m backend.api.alexa_model > alexa/interaction_model.json
```

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `ALEXA_SKILL_ID` | none | Requests from any other skill are rejected |
| `ALEXA_FACULTY_ID` | `alexa_demo_faculty` | Identity recorded for voice sessions |
| `ALEXA_FACULTY_NAME` | `Faculty` | Name the assistant uses for the speaker |
| `ALEXA_ANSWER_WAIT_SECONDS` | `5.5` | How long to wait before offering the answer on the next turn |
| `ALEXA_VOICE` | Alexa's own | An Amazon Polly voice, such as `Aditi` or `Raveena` |

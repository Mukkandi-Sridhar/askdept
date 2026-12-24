# Configuration

All settings are read from `.env`. Start from [.env.example](../.env.example) and restart the server after a change. Values in `.env` win over variables set in the shell.

## Required

| Variable | What it is |
|---|---|
| `OPENAI_API_KEY` | Used for answers and for indexing documents |
| `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` | Student records database |
| `AUTH_MODE` | `firebase` checks real logins. `dev` also accepts fake ones and is only for your own machine |

## Your college

| Variable | Default | Where it shows up |
|---|---|---|
| `APP_NAME` | `AskDept` | Page titles and the assistant's name |
| `COLLEGE_NAME` | `Example Institute of Technology` | Prompt |
| `COLLEGE_SHORT_NAME` | `EIT` | Pages and prompt |
| `DEPARTMENT_NAME` | `CSE` | Pages and prompt |
| `EMAIL_DOMAIN` | `example.edu` | Lets students sign in with only their register number |
| `LOGO_URL` | `/frontend/assets/logo.svg` | Pages. Put your own in `frontend/assets/local/` |
| `KNOWLEDGE_FILE` | `knowledge/example_college_profile.txt` | Facts indexed by `scripts/index_knowledge.py` |

## Firebase

| Variable | What it is |
|---|---|
| `FIREBASE_PROJECT_ID` | Project ID |
| `FIREBASE_SERVICE_ACCOUNT_PATH` | Path to the service account key. This is a secret; keep it outside the repository |
| `FIREBASE_WEB_API_KEY`, `FIREBASE_WEB_APP_ID` | From your web app's config in the Firebase console. Sent to the browser |
| `FIREBASE_AUTH_DOMAIN` | Defaults to `<project id>.firebaseapp.com` |
| `FIREBASE_MEASUREMENT_ID` | Only if you want Google Analytics |

## Models and limits

| Variable | Default |
|---|---|
| `OPENAI_CHAT_MODEL` | `gpt-4.1-mini` |
| `OPENAI_EMBEDDING_MODEL` | `text-embedding-3-small`. Index your documents again if you change it |
| `CHAT_REQUESTS_PER_MINUTE` | `20` per user |
| `MAX_UPLOAD_MB` | `25` |

Alexa settings are covered in the [Alexa guide](../alexa/README.md). Timeouts, storage paths and Langfuse keys are listed in `.env.example`.

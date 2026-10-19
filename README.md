# Department AI MVP

This repository is now shaped around one production-style vertical slice:

- FastAPI backend
- Firebase Authentication gate
- Firestore-ready student data access
- Local CSV fallback for development only
- LLM-driven routing and response generation
- Strict response builder
- Student data validation before response
- Tool timeouts
- Structured request logging
- PDF-only RAG with Chroma
- Thin Gradio test UI

The goal is not to build every department feature at once. Phase 1 proves one safe flow end to end:

```text
Student logs in
Frontend calls /chat
Backend verifies identity
Backend gets the student's reg_no
Intent is detected
Tool is called with timeout
Response is validated and structured
Request is logged
JSON is returned
```

## Phase 1 Scope

Supported questions:

- "Do I have backlogs?"
- "Do I have pending subjects?"
- "What is my CGPA?"
- "Am I placement ready?"
- Department document/PDF questions after PDF upload
- greetings and casual conversation such as "hi" or "hello"

Not included yet:

- Faculty flows
- HOD analytics
- Marks module
- Multi-turn clarification sessions
- Dashboards

## Project Structure

```text
backend/
  main.py                 FastAPI app
  api/chat.py             /chat pipeline
  api/upload.py           /upload_pdf endpoint
  auth/firebase_auth.py   Firebase token verification and dev auth
  database/firestore.py   Firestore access plus local CSV fallback
  database/validation.py  Student data validation
  llm/intent.py           Query normalization
  llm/brain.py            LLM routing and answer generation
  llm/responses.py        Single response builder
  rag/                    PDF ingestion and retrieval
  tools/tools.py          Phase 1 tool layer

frontend/gradio_app.py    Thin UI that calls FastAPI
frontend/firebase_app.js  Firebase Web SDK config for future browser auth
scripts/import_students_to_firestore.py
students_data_new.csv     Seed/local development data
```

## Setup

Python 3.10+ is recommended.

Create a virtual environment and install dependencies:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Copy `.env.example` to `.env`.

For local development against Firestore with dev tokens, use:

```env
AUTH_MODE=dev
DATA_BACKEND=firestore
FIREBASE_SERVICE_ACCOUNT_PATH=C:\Users\sridh\Downloads\your-project-firebase-adminsdk-fbsvc-688bd70b2e.json
GOOGLE_APPLICATION_CREDENTIALS=C:\Users\sridh\Downloads\your-project-firebase-adminsdk-fbsvc-688bd70b2e.json
FIREBASE_PROJECT_ID=your-project
```

In this mode, call `/chat` with:

```text
Authorization: Bearer dev:21XX1A0501
```

For production, use Firebase:

```env
AUTH_MODE=firebase
DATA_BACKEND=firestore
FIREBASE_SERVICE_ACCOUNT_PATH=C:\Users\sridh\Downloads\your-project-firebase-adminsdk-fbsvc-688bd70b2e.json
GOOGLE_APPLICATION_CREDENTIALS=C:\Users\sridh\Downloads\your-project-firebase-adminsdk-fbsvc-688bd70b2e.json
FIREBASE_PROJECT_ID=your-project
FIREBASE_WEB_API_KEY=<firebase_web_api_key>
```

On Windows PowerShell, start the backend in real Firebase mode with:

```powershell
$env:AUTH_MODE="firebase"
$env:DATA_BACKEND="firestore"
uvicorn app:app --reload
```

Production mode requires real Firebase ID tokens and `users/{uid}` documents with
`role` and `reg_no` fields. Dev mode skips `users/{uid}` and maps
`Bearer dev:<reg_no>` directly to a synthetic student profile.

Dev auth supports these local-only formats:

```text
Bearer dev:<reg_no>
Bearer dev:student:<reg_no>
Bearer dev:faculty:<faculty_id>
Bearer dev:hod:<faculty_id>
```

## Run Backend

```bash
uvicorn app:app --reload
```

Open the browser UI at:

```text
http://127.0.0.1:8000/
```

Health check:

```bash
GET http://127.0.0.1:8000/health
```

Chat request:

```bash
POST http://127.0.0.1:8000/chat
Authorization: Bearer dev:21XX1A0501
Content-Type: application/json

{
  "message": "Do I have backlogs?"
}
```

Expected response shape:

```json
{
  "status": "answered",
  "intent": "student_data_query",
  "answer": "You currently have 0 backlogs.",
  "data": {
    "reg_no": "21XX1A0501",
    "name": "Test Student",
    "cgpa": 7.83,
    "backlogs": 0,
    "risk": "Medium",
    "performance": "Good Performer",
    "placement": "Placement possible after improvement"
  },
  "tool_used": "get_student_data",
  "error": null,
  "duration_ms": 120
}
```

## Browser UI

The FastAPI app now serves a simple browser client at `/` that:

- signs in with Firebase email/password
- loads `/me`
- sends questions to `/chat`
- uploads PDFs to `/upload_pdf`

Use the reference student login after Firebase Email/Password is enabled:

```text
Email: student.test@example.edu
Password: <student_login_code>
```

## Run Gradio Client

Start the backend first, then:

```bash
python frontend/gradio_app.py
```

Use `dev:21XX1A0501` as the token in local development.

## Firebase Web Config

The browser Firebase config is stored in `frontend/firebase_app.js`. Use it later
from a proper web frontend to sign in users and send Firebase ID tokens to
`/chat`:

```text
Authorization: Bearer <firebase_id_token>
```

This web config is not the service account. The backend still uses the Admin SDK
credentials from `GOOGLE_APPLICATION_CREDENTIALS`.

## Import Students To Firestore

After configuring Firebase credentials:

```bash
python scripts/import_students_to_firestore.py
```

This imports `students_data_new.csv` into:

```text
students/{reg_no}
```

Faculty records live in `faculty_data.json` (gitignored — not committed, since it
holds real staff PII). Copy `faculty_data.example.json` to `faculty_data.json` and
fill in real records, then import with:

```bash
python scripts/import_faculty_to_firestore.py
```

This imports the configured faculty profiles into:

```text
faculty/{faculty_id}
```

Create real Firebase Auth role mappings with:

```bash
python scripts/set_user_mapping.py --uid <firebase_uid> --role student --reg-no 21XX1A0501 --email <email> --login-code <student_login_code>
python scripts/set_user_mapping.py --uid <firebase_uid> --role hod --faculty-id faculty_test_id --email hod.test@example.edu --login-code <faculty_login_code>
```

Faculty and HOD logins are recognized by `/chat`, but their chat tools are not
enabled yet.

Default login codes follow this rule:

```text
FIRST 4 LETTERS OF NAME + BIRTH YEAR
```

Examples:

```text
Test Student + 2006 -> TEST2006
Dr. Jane Faculty + 1980 -> JANE1980
```

Create test Firebase Auth users and mappings in one step:

```bash
python scripts/create_auth_user.py --email student.test@example.edu --role student --reg-no 21XX1A0501 --name "Test Student" --birth-year 2006
python scripts/create_auth_user.py --email hod.test@example.edu --role hod --faculty-id faculty_test_id
```

Student records do not currently include date of birth, so student users need
`--birth-year` or `--date-of-birth` unless you pass `--password` manually.
Faculty and HOD users can infer name and date of birth from `faculty/{faculty_id}`.

Preview generated login codes without creating Firebase Auth users:

```bash
python scripts/create_auth_user.py --email student.test@example.edu --role student --reg-no 21XX1A0501 --name "Test Student" --birth-year 2006 --dry-run
python scripts/create_auth_user.py --email hod.test@example.edu --role hod --faculty-id faculty_test_id --dry-run
```

Before running these commands, enable Firebase Authentication:

```text
Firebase Console -> Authentication -> Get started -> Sign-in method -> Email/Password -> Enable
```

You can also try enabling email/password programmatically first:

```bash
python scripts/enable_firebase_auth.py
```

If this script reports a billing requirement, use the Firebase Console path above.

Get a Firebase ID token for testing:

```bash
python scripts/get_id_token.py --email student.test@example.edu --password <student_login_code>
```

Use that token with:

```text
Authorization: Bearer <firebase_id_token>
```

Verify auth/profile wiring with:

```text
GET /me
```

Run the full real-student auth smoke test with:

```bash
python scripts/verify_student_flow.py --email student.test@example.edu --password <student_login_code> --expect-reg-no 21XX1A0501
```

This checks:

```text
GET /me
POST /chat -> Do I have backlogs?
POST /chat -> What is my CGPA?
POST /chat -> Am I placement ready?
```

You can also pass an existing Firebase ID token directly:

```bash
python scripts/verify_student_flow.py --token <firebase_id_token> --expect-reg-no 21XX1A0501
```

Run the local failure-contract checks with:

```bash
python scripts/run_chat_contract_checks.py
```

Run the local document-flow verification with:

```bash
python scripts/verify_document_flow.py
```

This checks:

```text
POST /upload_pdf -> indexes a sample PDF
POST /chat -> matching document question returns document_query with sources
POST /chat -> unrelated document question returns no_document_match
```

Run the full student MVP bootstrap with one command:

```bash
python scripts/bootstrap_student_mvp.py
```

This runs, in order:

```text
local failure-contract checks
auth enable attempt
reference student creation
backend startup in AUTH_MODE=firebase
real student verification
```

## API Contract

Every response must go through `build_response()` and follow this shape:

```json
{
  "status": "answered | needs_clarification | error",
  "intent": "student_data_query | document_query | unclear_query | unknown",
  "answer": "User-facing answer",
  "data": {},
  "tool_used": "get_student_data | retrieve_documents | null",
  "error": null,
  "duration_ms": 120
}
```

## Security Notes

- Do not commit `.env`.
- Do not copy the Firebase service-account JSON into this repository.
- Rotate any OpenAI key that was ever pasted, pushed, or blocked by GitHub push protection.
- Student data is not stored in Chroma.
- Structured facts come from Firestore in production.
- PDF/circular/syllabus answers come from RAG.

## Voice assistant (Amazon Alexa / Echo Show)

The platform also runs as a hands-free voice assistant on Echo Show: free-form questions, role-based answers in ~2 s, and voice updates with spoken confirmation. See **[alexa/README.md](alexa/README.md)** for the architecture, engineering decisions and setup.

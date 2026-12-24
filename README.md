# Department AI

A question-answering assistant for a college department. Students ask about their own marks, backlogs and college rules. Faculty ask about the whole class, search resumes and update records. It works in the browser and on an Amazon Echo Show.

It was built for the Department of CSE (AI & ML) at EIT, Sampletown. The student and faculty records it uses there are not in this repository.

![Login page](docs/login.png)

## What you can ask

| Question | Where the answer comes from |
|---|---|
| "Do I have any backlogs?" | the student's own record in Neo4j |
| "Top 5 students by CGPA" | a read-only Cypher query, faculty only |
| "What is the attendance rule?" | department documents, with file and page |
| "Who knows Python?" | uploaded resumes |
| "Update Arjun's attendance to 85" | a write to Neo4j, faculty only, recorded in the audit log |

Students can only see their own record. In resume search they see classmates' names, register numbers and short snippets, with emails and phone numbers removed.

## How it works

```
Browser ──► POST /chat  ──┐
                          ├──► agent (OpenAI tool calling) ──► tools, checked by role
Echo Show ─► POST /alexa ─┘                                      │
                                         ┌───────────────┬───────┴───────┐
                                         ▼               ▼               ▼
                                   Neo4j: student   ChromaDB: docs   Firestore: roles,
                                   records          and resumes      chats, audit log
```

The model never touches a database directly. It picks from a fixed list of tools, and each tool checks the caller's role before it runs ([backend/mcp/server.py](backend/mcp/server.py)). The same tools are available to MCP clients at `/mcp/sse`, under the same checks.

Document search pulls the closest chunks from ChromaDB, and a small cross-encoder puts them in order. Documents marked faculty-only are left out of student results.

## Setup

You need Python 3.10 or newer, Neo4j 5, an OpenAI API key, and a Firebase project if you want the web login.

**1. Install**

```bash
git clone https://github.com/Mukkandi-Sridhar/Department_Rag-Mcp.git
cd Department_Rag-Mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

On Windows, activate with `.venv\Scripts\activate`. To read text from uploaded images, also install [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html).

**2. Start Neo4j**

If you don't have it already, Docker is the quickest way:

```bash
docker run -d --name neo4j -p 7474:7474 -p 7687:7687 -e NEO4J_AUTH=neo4j/choose-a-password neo4j:5
```

Put that password and your OpenAI key in `.env`.

**3. Load some data**

```bash
python scripts/migrate_to_neo4j.py
python scripts/index_knowledge.py
```

The first command loads five made-up students from `students.example.csv`. For your own, make a CSV with the same columns and point `CSV_PATH` at it. The second indexes the college profile in `knowledge/`. If you copy `faculty_data.example.json` to `faculty_data.json` and fill it in, the faculty directory is indexed as well.

**4. Try it without Firebase**

Set `AUTH_MODE=dev` in `.env` and start the server:

```bash
uvicorn app:app --reload
```

Then ask as a faculty member:

```bash
curl -s http://127.0.0.1:8000/chat -H "Authorization: Bearer dev:FACULTY" -H "Content-Type: application/json" -d '{"message": "Top 3 students by CGPA", "stream": false}'
```

Use `dev:21XX1A0501` to ask as that student. In dev mode anyone who can reach the server can claim to be faculty, so keep it on your own machine.

**5. Set up the web login**

1. Create a Firebase project. Turn on Email/Password sign-in and Firestore.
2. Download a service account key, keep it outside the repository, and set its path in `.env` along with the project ID.
3. Replace the config in [frontend/js/firebase_app.js](frontend/js/firebase_app.js) with your own web app's config. The one there belongs to the original project.
4. Publish [firestore.rules](firestore.rules) to your project. This matters: the backend reads each user's role from Firestore, and these rules stop users from changing it.
5. Set `AUTH_MODE=firebase` and create accounts:

```bash
python scripts/create_auth_user.py --role faculty --faculty-id F001 --email you@example.edu
python scripts/create_auth_user.py --role student --reg-no 21XX1A0501 --email 21xx1a0501@example.edu
```

Each command prints a random password unless you pass `--password`. Restart the server and sign in at <http://127.0.0.1:8000>. To create accounts for a whole class from the CSV, use `scripts/setup_all_students.py`.

**6. Set up Alexa**

See [alexa/README.md](alexa/README.md).

## Using it for another college

EIT is still written into a few places:

- the system prompt in `backend/llm/brain.py`
- `knowledge/eit_college_profile.txt`, and the wording in `scripts/index_knowledge.py`
- the `@example.edu` login shortcut in `frontend/js/login.js`
- page titles and logos in `frontend/`

Moving these into configuration would make a good first contribution.

## Project layout

```
backend/
  api/            HTTP endpoints: chat, uploads, resumes, admin, tracing, Alexa
  auth/, core/    token checks, settings, roles, audit log
  database/       Neo4j and Firestore access
  llm/            the agent loop and its prompt
  mcp/            the tools and their role checks
  rag/            document parsing, indexing and search
frontend/         plain HTML, CSS and JavaScript, served by the backend
alexa/            Alexa interaction model and guide
scripts/          data import, account setup, Alexa smoke test
knowledge/        public facts about the college
promo/            source of the department expo film
tests/
```

Interactive API docs are at `/docs` while the server is running.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests run offline and need no API keys. To try the voice flow against your real data, run `python scripts/alexa_smoke_test.py`.

## Known limits

- Answers come from a language model and can be wrong. Check anything important against the source.
- Questions, along with the records and document text needed to answer them, are sent to OpenAI. If Langfuse is configured, they are sent there too. Make sure your institution allows that before loading real student data.
- `/chat` has no rate limiting. Add some before putting it on the public internet.
- Old `.doc` files aren't supported. Convert them to `.docx`.

## Contributing

Bug reports and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md), and [SECURITY.md](SECURITY.md) for security problems.

## License

The code is under the [MIT License](LICENSE). The EIT and department names and logos belong to their owners and are not covered by it, so replace them in your own version.

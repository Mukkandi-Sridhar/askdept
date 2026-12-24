# Troubleshooting

**"Sorry, something went wrong while answering that."**
The real error is in the server log. It is usually an expired OpenAI key (`401`) or no remaining quota (`429`).

**A setting in the shell has no effect.**
`.env` wins. Change it there and restart.

**Every student question finds nothing.**
Check that Neo4j is running and that you ran `python scripts/migrate_to_neo4j.py`.

**The assistant doesn't know about the college.**
Run `python scripts/index_knowledge.py`. Run it again after editing the knowledge file.

**Document search fails after changing the embedding model.**
Vectors from different models can't be mixed. Delete the folder in `CHROMA_DIR` and index everything again.

**The login page loads but sign-in fails.**
Check `FIREBASE_WEB_API_KEY` and `FIREBASE_PROJECT_ID`, and that Email/Password sign-in is on. If the account works but has no access, it has no role yet: use `scripts/create_auth_user.py` or `scripts/set_user_mapping.py`.

**An upload is refused.**
The file is too large, has an unsupported type, or appears to contain a password or key. Old `.doc` files need converting to `.docx`.

**The first start is slow.**
The model that ranks search results is downloaded once. After that, set `HF_HUB_OFFLINE=1`.

**Alexa says it is taking longer than usual.**
Say "what did you find" after a moment. See the [Alexa guide](../alexa/README.md) for the timing limits.

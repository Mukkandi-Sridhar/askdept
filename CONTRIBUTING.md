# Contributing

For anything bigger than a small fix, open an issue first so we can agree on the approach.

1. Fork the repository and follow the setup in the [README](README.md).
2. Create a branch from `main`.
3. Make the change, and add a test if it affects behaviour.
4. Run `python -m pytest`.
5. Open a pull request saying what changed and how you checked it.

## Things to watch

- Never commit real student or staff data, `.env`, or a service account key. Use made-up names and register numbers like `21XX1A0501`.
- A new tool goes in `backend/mcp/server.py` with its role check inside `process_tool_call`. Add it to the role lists in `backend/llm/brain.py`, and to `tests/test_access_control.py` if students must not use it.
- Alexa gives up on a request after about eight seconds. If you change the voice path, run `python scripts/alexa_smoke_test.py` and check the timings.
- After editing the phrases in `backend/api/alexa_model.py`, regenerate the model file:

```bash
python -m backend.api.alexa_model > alexa/interaction_model.json
```

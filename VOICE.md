# Trial Information Line

A voice agent for PharmaScope. A caller asks for recruiting clinical trials of a drug. It runs in the browser; there is no phone number. It is a demonstration, not a medical service.

```
Browser (TypeScript, Vapi web SDK) -> Vapi (speech to text, LLM, text to speech)
      -> POST /api/voice/webhook (FastAPI) -> RxNorm (drug names), ClinicalTrials.gov (trials)
      -> SQLite call log -> truth check after the call -> Voice tab
```

## What the server enforces

The prompt asks the model to behave. These rules hold even if it does not:

- The webhook needs a bearer token. With no token set, it refuses everyone.
- `find_trials` accepts only a name that `resolve_drug` returned in the same call.
- After two drug-name attempts without a search, the tool tells the agent to hand over.
- A source that fails twice returns an error to speak. Vapi ignores any status other than 200, so errors are sent inside a 200 reply.
- A repeated tool call gets the first answer, so no second ticket is made.
- With a place, at least one site there must itself be recruiting, not just the trial.

## The truth check

After the call, code compares each number the agent spoke with the tool results from that call. It is a report, not a block: the caller has already heard the number. It checks numbers only, so a wrong title or sponsor passes.

## What the server cannot check

- That the caller really said yes to the drug name.
- Two drugs that share their first five letters, such as prednisone and prednisolone. The read-back spells only five.
- That the agent always recognises a side effect. That is the model's decision, and the test calls measure it.
- Trials on other registries, such as India's CTRI.

## Metrics

Contained means a successful search and no handoff. It does not prove the caller was satisfied. Side-effect and medical-advice calls are counted separately, because those should reach a human.

## Privacy

This app stores tool results, timings, the outcome and the few words around a number that failed the check. It stores no audio and no transcript. Vapi keeps call data under its own retention rules. Use made-up callers.

## Setup

1. **Token.** In `backend/`: `python -c "import secrets, pathlib; pathlib.Path('.env').write_text('VOICE_WEBHOOK_TOKEN=' + secrets.token_urlsafe(32))"`. The file is ignored by git.
2. **Vapi credential.** In the Vapi dashboard, add a Bearer Token custom credential holding that token (the part after `=`). Copy the credential id.
3. **Backend.** In `backend/`: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8900 --env-file .env`
4. **Tunnel.** `ngrok http 8900`. Copy the https address. The tunnel exposes the whole API while it is open, so close it after testing. The call log answers this machine only.
5. **Assistant.** In `backend/`: `python voice_assistant.py --url https://YOUR-TUNNEL --credential CREDENTIAL_ID`. It prints the assistant id. To change the prompt later, edit the file and run it again with `--assistant ID`.
6. **Browser keys.** Create `frontend/.env.local`. The public key is meant for browsers; never put the private key here.
   ```
   VITE_VAPI_PUBLIC_KEY=...
   VITE_VAPI_ASSISTANT_ID=...
   ```
7. **Frontend.** In `frontend/`: `npx vite --port 5190`, then open http://localhost:5190 and choose Voice.

Backend tests: `pip install -r requirements-dev.txt`, then `python -m pytest` in `backend/`.

# CLAUDE.md

Read and follow [AGENTS.md](AGENTS.md). It is the single source of truth for how code is written in this repo.

Project notes:
- Voice is Gemini Live (speech-to-speech, `google-genai`, free tier), default `gemini-3.8-live`, client pinned to API `v1beta` (Live models 404 elsewhere). Summaries use `gemini-3.5-flash-lite`.
- Calls run on Twilio Agent Connect: the number posts to `/twiml`, which streams the call to `/ws`; `motodesk/voice.py` (a TAC voice provider) runs one `Call` per phone call. `/talk` (`motodesk/browser.py`, needs `TALK_PASSWORD`) places the same call from a browser with the Voice JS SDK. Needs `TWILIO_API_KEY`/`TWILIO_API_SECRET` and `TWILIO_VOICE_PUBLIC_DOMAIN` besides the account SID, auth token and number.
- Test in text mode (`uv run motodesk-chat`) before voice; `uv run pytest -q` is offline.

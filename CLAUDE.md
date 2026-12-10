# CLAUDE.md

Read and follow [AGENTS.md](AGENTS.md). It is the single source of truth for how code is written in this repo.

Project notes:
- Voice is Gemini Live (speech-to-speech, `google-genai`, free tier), default `gemini-3.8-live`, client pinned to API `v1beta` (Live models 404 elsewhere). Summaries use `gemini-3.5-flash-lite`.
- Two transports share one `Call`: browser `/talk` (free) and Twilio Media Streams `/stream`. Twilio is optional.
- Test in text mode (`uv run motodesk-chat`) before voice; `uv run pytest -q` is offline.

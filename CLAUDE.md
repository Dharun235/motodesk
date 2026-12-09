# CLAUDE.md

Read and follow [AGENTS.md](AGENTS.md). It is the single source of truth for how code is written in this repo.

Project notes:
- The voice agent's LLM is Google Gemini via the official `google-genai` SDK (free tier). Default `gemini-3.5-flash-lite`, overridable via `MODEL` env.
- Call history is append-only, and model turns are stored whole: Gemini needs its thought signatures returned with function calls.
- Test agent behaviour in text mode (`uv run motodesk-chat`) before spending call minutes.

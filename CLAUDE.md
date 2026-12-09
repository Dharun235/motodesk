# CLAUDE.md

Read and follow [AGENTS.md](AGENTS.md). It is the single source of truth for how code is written in this repo.

Project notes:
- The voice agent's LLM is OpenAI via the official `openai` SDK (Responses API). Default `gpt-5.4-mini`, overridable via `MODEL` env.
- Conversation state is chained with `previous_response_id`; only commit `last_id` after a response finishes without pending tool calls.
- Test agent behaviour in text mode (`uv run motodesk-chat`) before spending call minutes.

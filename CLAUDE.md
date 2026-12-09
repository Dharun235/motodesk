# CLAUDE.md

Read and follow [AGENTS.md](AGENTS.md). It is the single source of truth for how code is written in this repo.

Claude-specific notes:
- Model calls go through the official `anthropic` Python SDK only. Default model `claude-opus-5-5`, overridable via `MODEL` env.
- Conversation history is append-only (preserved thinking). Never edit or truncate past turns; add context in new turns instead.
- Test agent behaviour in text mode (`uv run motodesk-chat`) before spending call minutes.

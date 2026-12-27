# AGENTS.md

Rules for any human or AI agent writing code in this repo.

## Philosophy (Karpathy-style)
- Minimal, direct, readable. The smallest code that fully solves the problem.
- No redundancy. One way to do each thing. Delete before adding.
- Only essentials. No speculative abstractions, plugin systems, base classes, or config layers "for later".
- Flat over nested. Plain functions and dicts over class hierarchies. A class only when it holds real state.
- Explicit over clever. Readable top-to-bottom; a newcomer should follow a call in one pass.

## Code rules
- Python 3.12+, managed with `uv`. Add a dependency only if it removes real code.
- Every module and public function has a short docstring: what it does, not how.
- Comments explain *why*, never restate the code.
- Type hints on function signatures.
- No dead code, no commented-out code, no TODO without an issue.
- Errors: fail loudly in dev; on a live call, degrade gracefully (the caller must always hear something).
- Secrets only from env (`.env`, never committed). Never log tokens or full phone numbers.
- Showroom data lives in `data/showroom.json`. Code never hardcodes bikes, prices, or business facts.

## Layout
- `motodesk/app.py`    Mounts the Twilio Agent Connect phone routes; call page, admin page and its data.
- `motodesk/auth.py`   Password sign-in for the two pages.
- `motodesk/web/`      The two pages, their text in every language, and shared styles.
- `motodesk/voice.py`  Agent Connect voice provider: Media Stream <-> Gemini Live `Call`.
- `motodesk/browser.py` Calls from a browser: Voice JS SDK access tokens and live captions.
- `motodesk/limits.py` Daily call limits.
- `motodesk/agent.py`  One call: Gemini Live session, interruptions, tool dispatch, end/transfer.
- `motodesk/memory.py` Post-call summaries = caller memory.
- `motodesk/audio.py`  mu-law / resampling for the phone line.
- `motodesk/eval.py`   Scripted calls against the real model (`uv run motodesk-eval`).
- `motodesk/tools.py`  Tool schemas and implementations.
- `motodesk/store.py`  Showroom data + SQLite (calls, test rides, callbacks, waitlist).
- `motodesk/sheets.py` Google Sheets mirror of those tables (free-host persistence).
- `motodesk/cli.py`    Text-mode chat with the same agent, for cheap iteration.
- `motodesk/dev.py`    One-command phone testing: tunnel, Twilio webhook, server.
- `tests/`             pytest; tools and store are tested without network.

## Workflow
- Build the whole system end to end first, then iterate one part at a time.
- Before committing: `uv run ruff check . && uv run pytest -q`.
- Small commits, Conventional Commit messages.

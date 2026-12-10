"""Text-mode chat with the same Gemini Live session the voice channels use. Free and quick for prompt work."""

import asyncio

from dotenv import load_dotenv

load_dotenv()

from motodesk.agent import Call  # noqa: E402


async def chat(phone: str = "text-mode") -> None:  # not a +E.164 number, so SMS is never really sent
    """REPL: your line is the caller's speech; printed text is the transcript of what Maya says aloud."""
    turn, ended = asyncio.Event(), asyncio.Event()

    async def emit(kind: str, data) -> None:
        if kind == "said":
            print(data, end="", flush=True)
        elif kind == "turn":
            turn.set()
        elif kind == "end":
            print(f"\n[call ends: {data}]")
            ended.set()

    async with Call(phone, emit) as call:
        print("Caller (Ctrl-D to hang up)\n")
        await call.say("[The call just connected. Greet the caller in one sentence.]")
        while not ended.is_set():
            await turn.wait()
            turn.clear()
            if ended.is_set():
                break
            try:
                text = await asyncio.to_thread(input, "\n> ")
            except EOFError:
                break
            await call.say(text)


def main() -> None:
    asyncio.run(chat())

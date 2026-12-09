"""Text-mode chat with the same agent the phone line uses. Iterate on prompts here; it costs no call minutes."""

import asyncio
import json

from dotenv import load_dotenv

load_dotenv()

from motodesk.agent import Call  # noqa: E402


async def chat(phone: str = "text-mode") -> None:  # not a +E.164 number, so SMS is never really sent
    """REPL: your line is the caller's speech, printed tokens are what the caller would hear."""

    async def send(msg: dict) -> None:
        if msg["type"] == "text":
            print(msg["token"], end="\n" if msg["last"] else "", flush=True)
        else:
            print(f"\n[relay <- {json.dumps(msg, ensure_ascii=False)}]")

    call = Call(send, phone=phone)
    print("Caller (Ctrl-D to hang up)")
    while True:
        try:
            text = await asyncio.to_thread(input, "\n> ")
        except EOFError:
            return
        call.on_prompt(text)
        await call.task
        if call.pending:
            return


def main() -> None:
    asyncio.run(chat())

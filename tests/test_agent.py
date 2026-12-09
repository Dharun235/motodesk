"""The Claude tool loop, driven by a scripted fake stream instead of the API."""

import asyncio
import json
from types import SimpleNamespace as NS

from motodesk import agent


class FakeStream:
    """Mimics the SDK's message stream: text events, then a final message."""

    def __init__(self, text: str, content: list, stop_reason: str):
        self.events = [NS(type="text", text=text)] if text else []
        self.msg = NS(content=content, stop_reason=stop_reason)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def __aiter__(self):
        async def gen():
            for e in self.events:
                yield e
        return gen()

    async def get_final_message(self):
        return self.msg


def fake_client(turns: list[FakeStream]):
    it = iter(turns)
    return NS(beta=NS(messages=NS(stream=lambda **kw: next(it))))


def run_turn(monkeypatch, turns, prompt="hi"):
    sent = []

    async def send(m):
        sent.append(m)

    fake = fake_client(turns)
    monkeypatch.setattr(agent, "client", lambda: fake)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0))  # skip the goodbye-playback wait

    async def go():
        call = agent.Call(send, phone="+914")
        call.on_prompt(prompt)
        await call.task
        return call

    return asyncio.run(go()), sent


def test_tool_loop_streams_text_and_appends_pairs(monkeypatch):
    use = NS(type="tool_use", id="t1", name="bike_details", input={"bike": "Activa"})
    call, sent = run_turn(monkeypatch, [
        FakeStream("One moment.", [NS(type="text", text="One moment."), use], "tool_use"),
        FakeStream("Activa is in stock.", [NS(type="text", text="Activa is in stock.")], "end_turn"),
    ])
    roles = [m["role"] for m in call.messages]
    assert roles == ["user", "assistant", "user", "assistant"]
    result = json.loads(call.messages[2]["content"][0]["content"])
    assert result["bike"] == "Honda Activa"
    tokens = "".join(m["token"] for m in sent if m["type"] == "text")
    assert tokens == "One moment. Activa is in stock." and sent[-1]["last"] is True


def test_language_switch_and_end_call(monkeypatch):
    lang = NS(type="tool_use", id="t1", name="switch_language", input={"language": "ta-IN"})
    end = NS(type="tool_use", id="t2", name="end_call", input={})
    call, sent = run_turn(monkeypatch, [
        FakeStream("", [lang], "tool_use"),
        FakeStream("Nandri!", [NS(type="text", text="Nandri!"), end], "tool_use"),
        FakeStream("", [NS(type="text", text="")], "end_turn"),
    ])
    assert {"type": "language", "ttsLanguage": "ta-IN", "transcriptionLanguage": "ta-IN"} in sent
    assert sent[-1] == {"type": "end", "handoffData": json.dumps({"action": "end"})}


def test_bad_tool_args_become_error_results(monkeypatch):
    bad = NS(type="tool_use", id="t1", name="emi_quote", input={"bike": "Activa"})
    call, _ = run_turn(monkeypatch, [
        FakeStream("", [bad], "tool_use"),
        FakeStream("Sorry, how much down payment?", [NS(type="text", text="x")], "end_turn"),
    ])
    assert call.messages[2]["content"][0]["is_error"] is True


def test_interrupt_note_reaches_next_turn(monkeypatch):
    async def go():
        call = agent.Call(lambda m: asyncio.sleep(0), phone="")
        call.on_interrupt("The Activa costs")
        call.task = None
        monkeypatch.setattr(agent.Call, "_reply", lambda self: asyncio.sleep(0))
        call.on_prompt("what colours?")
        await call.task
        return call

    call = asyncio.run(go())
    assert call.messages[-1]["content"].startswith('[You were cut off; the caller only heard: "The Activa costs"]')

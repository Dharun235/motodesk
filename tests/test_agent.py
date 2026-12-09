"""The OpenAI tool loop, driven by a scripted fake stream instead of the API."""

import asyncio
import json
from types import SimpleNamespace as NS

from motodesk import agent


class FakeStream:
    """Mimics a streamed Responses API call: text deltas, then response.completed."""

    def __init__(self, text: str, output: list, rid: str = "r"):
        self.events = [NS(type="response.output_text.delta", delta=text)] if text else []
        self.events.append(NS(type="response.completed", response=NS(id=rid, output=output)))

    def __aiter__(self):
        async def gen():
            for e in self.events:
                yield e
        return gen()


def fn(name: str, args: dict, call_id: str = "c1"):
    return NS(type="function_call", name=name, arguments=json.dumps(args), call_id=call_id)


def fake_client(turns: list[FakeStream]):
    it, requests = iter(turns), []

    async def create(**kw):
        requests.append(kw)
        return next(it)

    return NS(responses=NS(create=create, requests=requests))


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


def test_tool_loop_streams_text_and_chains_responses(monkeypatch):
    msg = NS(type="message")
    call, sent = run_turn(monkeypatch, [
        FakeStream("One moment.", [msg, fn("bike_details", {"bike": "Activa"})], "r1"),
        FakeStream("Activa is in stock.", [msg], "r2"),
    ])
    reqs = agent.client().responses.requests
    assert reqs[0]["input"] == [{"role": "user", "content": "hi"}] and reqs[0]["previous_response_id"] is None
    assert reqs[1]["previous_response_id"] == "r1"
    assert json.loads(reqs[1]["input"][0]["output"])["bike"] == "Honda Activa"
    assert call.last_id == "r2" and call.unsent == []
    tokens = "".join(m["token"] for m in sent if m["type"] == "text")
    assert tokens == "One moment. Activa is in stock." and sent[-1]["last"] is True


def test_language_switch_and_end_call(monkeypatch):
    call, sent = run_turn(monkeypatch, [
        FakeStream("", [fn("switch_language", {"language": "ta-IN"})]),
        FakeStream("Nandri!", [fn("end_call", {}, "c2")]),
        FakeStream("", []),
    ])
    assert {"type": "language", "ttsLanguage": "ta-IN", "transcriptionLanguage": "ta-IN"} in sent
    assert sent[-1] == {"type": "end", "handoffData": json.dumps({"action": "end"})}


def test_bad_tool_args_become_error_outputs(monkeypatch):
    run_turn(monkeypatch, [
        FakeStream("", [fn("emi_quote", {"bike": "Activa"})]),
        FakeStream("How much down payment?", []),
    ])
    assert "error" in json.loads(agent.client().responses.requests[1]["input"][0]["output"])


def test_interrupt_note_and_unanswered_turns_are_resent(monkeypatch):
    async def go():
        call = agent.Call(lambda m: asyncio.sleep(0), phone="")
        monkeypatch.setattr(agent.Call, "_reply", lambda self: asyncio.sleep(0))
        call.on_prompt("price of activa?")  # imagine this reply got cut off before finishing
        call.on_interrupt("The Activa costs")
        call.on_prompt("what colours?")
        await call.task
        return call

    call = asyncio.run(go())
    assert call.unsent[0] == "price of activa?"
    assert call.unsent[1].startswith('[You were cut off; the caller only heard: "The Activa costs"]')

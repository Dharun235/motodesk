"""The Gemini tool loop, driven by a scripted fake stream instead of the API."""

import asyncio
import json
from types import SimpleNamespace as NS

from google.genai import types

from motodesk import agent


def chunk(*parts: types.Part):
    return NS(candidates=[NS(content=NS(parts=list(parts)))])


def text(t: str) -> types.Part:
    return types.Part.from_text(text=t)


def fn(name: str, args: dict, call_id: str = "c1") -> types.Part:
    return types.Part(function_call=types.FunctionCall(id=call_id, name=name, args=args))


def fake_client(turns: list[list]):
    """Each turn is a list of chunks, returned as one streamed generate_content call."""
    it, requests = iter(turns), []

    async def stream(**kw):
        requests.append([c.model_copy(deep=True) for c in kw["contents"]])
        chunks = next(it)

        async def gen():
            for c in chunks:
                yield c
        return gen()

    return NS(aio=NS(models=NS(generate_content_stream=stream)), requests=requests)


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

    return asyncio.run(go()), sent, fake.requests


def test_tool_loop_streams_text_and_appends_pairs(monkeypatch):
    call, sent, reqs = run_turn(monkeypatch, [
        [chunk(text("One moment.")), chunk(fn("bike_details", {"bike": "Activa"}))],
        [chunk(text("Activa is ")), chunk(text("in stock."))],
    ])
    assert [c.role for c in call.history] == ["user", "model", "user", "model"]
    result = call.history[2].parts[0].function_response
    assert result.id == "c1" and result.response["result"]["bike"] == "Honda Activa"
    assert len(reqs[1]) == 3  # second request carries the tool result
    tokens = "".join(m["token"] for m in sent if m["type"] == "text")
    assert tokens == "One moment. Activa is in stock." and sent[-1]["last"] is True


def test_language_switch_and_end_call(monkeypatch):
    _, sent, _ = run_turn(monkeypatch, [
        [chunk(fn("switch_language", {"language": "ta-IN"}))],
        [chunk(text("Nandri!"), fn("end_call", {}, "c2"))],
        [chunk(text(" "))],
    ])
    assert {"type": "language", "ttsLanguage": "ta-IN", "transcriptionLanguage": "ta-IN"} in sent
    assert sent[-1] == {"type": "end", "handoffData": json.dumps({"action": "end"})}


def test_bad_tool_args_become_error_results(monkeypatch):
    call, _, _ = run_turn(monkeypatch, [
        [chunk(fn("emi_quote", {"bike": "Activa"}))],
        [chunk(text("How much down payment?"))],
    ])
    assert "error" in call.history[2].parts[0].function_response.response["result"]


def test_empty_reply_keeps_history_valid(monkeypatch):
    call, sent, _ = run_turn(monkeypatch, [[NS(candidates=[])]])
    assert [c.role for c in call.history] == ["user"] and "once more" in sent[0]["token"]


def test_interrupt_note_merges_into_unanswered_turn(monkeypatch):
    async def go():
        call = agent.Call(lambda m: asyncio.sleep(0), phone="")
        monkeypatch.setattr(agent.Call, "_reply", lambda self: asyncio.sleep(0))
        call.on_prompt("price of activa?")  # imagine this reply got cut off before finishing
        call.on_interrupt("The Activa costs")
        call.on_prompt("what colours?")
        await call.task
        return call

    call = asyncio.run(go())
    assert len(call.history) == 1
    assert call.history[0].parts[1].text.startswith('[You were cut off; the caller only heard: "The Activa costs"]')

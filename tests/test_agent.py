"""Call loop against a scripted fake Gemini Live session: audio and transcripts out, tools in, end after goodbye."""

import asyncio
from types import SimpleNamespace as NS

from google.genai import types

from motodesk import agent, memory
from motodesk.store import SHOWROOM


def content(**kw):
    base = dict(interrupted=None, model_turn=None, input_transcription=None, output_transcription=None, turn_complete=None)
    return NS(tool_call=None, server_content=NS(**{**base, **kw}))


def tool_call(name, /, **args):
    return NS(tool_call=NS(function_calls=[types.FunctionCall(id="1", name=name, args=args)]), server_content=None)


class FakeSession:
    """Replays one scripted batch of messages per receive() call, recording what the call sends back."""

    def __init__(self, script):
        self.script, self.sent = list(script), []

    async def receive(self):
        if not self.script:
            await asyncio.sleep(3600)
        for msg in self.script.pop(0):
            yield msg

    async def send_client_content(self, turns):
        self.sent.append(("text", turns.parts[0].text))

    async def send_realtime_input(self, audio):
        self.sent.append(("audio", len(audio.data)))

    async def send_tool_response(self, function_responses):
        self.sent.append(("tool", [r.response["result"] for r in function_responses]))


def run_call(monkeypatch, script, actions, phone="+911234"):
    session = FakeSession(script)

    class Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(agent, "client", lambda: NS(aio=NS(live=NS(connect=lambda **kw: Ctx()))))
    monkeypatch.setattr(memory, "summarise", lambda t: {"summary": "test", "temperature": "warm"})
    events = []

    async def emit(kind, data):
        events.append((kind, data))

    async def main():
        async with agent.Call(phone, emit) as call:
            await actions(call)
            await asyncio.sleep(0.05)

    asyncio.run(main())
    return events, session.sent


def test_audio_transcripts_and_tool_round_trip(monkeypatch):
    script = [[
        content(input_transcription=NS(text="Toucan price?")),
        content(model_turn=NS(parts=[NS(inline_data=NS(data=b"\x00\x01"))]), output_transcription=NS(text="One moment.")),
        tool_call("bike_details", bike="toucan"),
        content(turn_complete=True),
        content(output_transcription=NS(text="About ninety thousand.")),
        content(turn_complete=True),
    ]]
    events, sent = run_call(monkeypatch, script, lambda call: call.audio(b"\x00" * 320))
    kinds = [k for k, _ in events]
    assert kinds == ["heard", "audio", "said", "tool", "said", "turn"]  # the tool pause is not reported as a finished turn
    assert sent[0] == ("audio", 320)
    assert sent[1][0] == "tool" and sent[1][1][0]["bike"] == "Nilavu Toucan 125"


def test_end_call_ends_after_goodbye(monkeypatch):
    script = [[content(output_transcription=NS(text="Bye!")), tool_call("end_call"), content(turn_complete=True)]]
    events, _ = run_call(monkeypatch, script, lambda call: call.say("bye"))
    assert events[-1] == ("end", {"action": "end"})


def test_bad_tool_args_and_unstaffed_transfer_become_errors(monkeypatch):
    script = [[tool_call("emi_quote", bike="toucan"), tool_call("transfer_to_staff", reason="discount")]]
    _, sent = run_call(monkeypatch, script, lambda call: call.say("hi"))
    results = [r for kind, r in sent if kind == "tool"]
    assert "error" in results[0][0] and "error" in results[1][0]


def test_a_refused_booking_waits_for_the_caller_to_speak(monkeypatch):
    ride = dict(name="Meena", bike="Bulbul", date="2999-01-04", slot="16:00")
    script = [[
        content(input_transcription=NS(text="A test ride, Saturday at 4.")),
        tool_call("book_test_ride", **ride, caller_confirmed=False),
        tool_call("book_test_ride", **ride, caller_confirmed=True),  # nobody has said yes in between
        content(output_transcription=NS(text="Saturday at 4, is that right?")),
        content(input_transcription=NS(text="Yes.")),
        tool_call("book_test_ride", **ride, caller_confirmed=True),
    ]]
    _, sent = run_call(monkeypatch, script, lambda call: call.audio(b"\x00" * 320))
    results = [r[0] for kind, r in sent if kind == "tool"]
    assert "error" in results[0] and "error" in results[1] and results[2]["booking_id"]


def test_browser_callers_are_not_offered_a_text():
    assert "never offer to text" in agent.live_config("client:web-1").system_instruction
    assert "never offer to text" not in agent.live_config("+919800000000").system_instruction


def test_transfer_puts_caller_through_after_the_goodbye(monkeypatch):
    monkeypatch.setenv("STAFF_PHONE", "+919800000000")
    script = [[tool_call("transfer_to_staff", reason="discount"), content(turn_complete=True)],
              [content(output_transcription=NS(text="Connecting you.")), content(turn_complete=True)]]
    events, _ = run_call(monkeypatch, script, lambda call: call.say("hi"))
    assert events[-1] == ("end", {"action": "transfer", "reason": "discount", "phone": "+919800000000"})


def test_interruption_clears_playback(monkeypatch):
    events, _ = run_call(monkeypatch, [[content(interrupted=True)]], lambda call: call.say("wait"))
    assert ("clear", None) in events


def test_call_time_left_counts_down_from_the_limit(monkeypatch):
    _, sent = run_call(monkeypatch, [[tool_call("call_time_left")]], lambda call: call.say("how long?"))
    left = [r for kind, r in sent if kind == "tool"][0][0]
    assert 0 <= left["minutes"] * 60 + left["seconds"] <= agent.MAX_CALL_SECONDS
    assert SHOWROOM["owner"] in agent.SYSTEM

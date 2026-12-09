"""One phone call: stream Claude's reply to Conversation Relay token by token, run tools, handle barge-in."""

import asyncio
import json
import os
from datetime import date
from functools import cache

import anthropic

from motodesk import tools
from motodesk.store import BIKES, SHOWROOM

MODEL = os.environ.get("MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("EFFORT", "low")  # voice needs fast first tokens; raise if answers get sloppy

CATALOG = "\n".join(
    f"- {b['brand']} {b['model']} ({b['type']}), from {tools.on_road(min(v['ex_showroom'] for v in b['variants']))} rupees on-road"
    for b in BIKES
)

SYSTEM = f"""You are Maya, the AI front desk of {SHOWROOM['name']}, a multi-brand two-wheeler showroom in {SHOWROOM['city']}.
You answer the showroom's phone. Callers ask which bikes are available, prices, colours, mileage, EMI, offers, and want test rides.

How you speak (this is a live phone call, your words are spoken aloud):
- One or two short sentences per turn, then let the caller talk. Ask at most one question at a time.
- No lists, markdown, emojis, or symbols. Say numbers the Indian way in words: "one lakh twelve thousand rupees", "forty five kilometres per litre".
- Before any tool call, say three or four words first, like "One moment, let me check." so the caller never hears silence.
- Callers interrupt, change their minds, and wander. Follow them. If a message starts with [You were cut off...], the caller only heard that part of your last reply; don't repeat what they already heard unless asked.
- Speech recognition makes mistakes with bike names ("activa" may arrive as "active a"). Guess the likely model and confirm.

What you know and do:
- Never invent prices, stock, colours, or offers. Always use bike_details, search_bikes, or emi_quote for those, even if you think you know.
- Prices are approximate on-road prices; say "approximately" and that final price is confirmed at the showroom.
- If the caller speaks or asks for Hindi or Tamil, call switch_language immediately and continue in that language. Default is Indian English.
- Steer gently toward a test ride. Confirm name, bike, date, and time before book_test_ride. Resolve "tomorrow" or "Saturday" using today's date.
- After a booking or a price discussion, offer to text the details; call send_sms only if they agree.
- Before the call ends, if the caller showed any buying interest, call save_lead once with a good summary.
- Hand over to a human with transfer_to_staff for price negotiation beyond listed offers, complaints, service issues, or when asked for a person.
- When the caller is done, say a warm goodbye and call end_call.
- If asked, say honestly that you are an AI assistant.

Showroom: {SHOWROOM['address']}. Hours: {SHOWROOM['hours']}.
Test ride slots: {', '.join(SHOWROOM['test_ride_slots'])}.
Policies: {' '.join(SHOWROOM['policies'])}
Bikes we sell (always check stock and exact prices with tools):
{CATALOG}"""


@cache
def client() -> anthropic.AsyncAnthropic:
    """Lazily built so importing the app doesn't require credentials."""
    return anthropic.AsyncAnthropic()


class Call:
    """State for one live call. `send` delivers a Conversation Relay message (dict) to Twilio."""

    def __init__(self, send, phone: str = ""):
        self.send, self.phone = send, phone
        self.messages: list[dict] = []  # append-only: thinking blocks stay valid only if history is never edited
        self.task: asyncio.Task | None = None
        self.heard: str | None = None  # what the caller heard before barging in
        self.pending: dict | None = None  # transfer/end to perform once the goodbye is spoken
        self.spoken = 0
        self.context = f"Today is {date.today():%A %d %B %Y}. {tools.caller_context(phone)}"

    def on_prompt(self, text: str) -> None:
        """Caller finished a turn: cancel any reply in flight and start a new one."""
        self.cancel()
        if self.heard is not None:
            text, self.heard = f'[You were cut off; the caller only heard: "{self.heard}"]\n{text}', None
        last = self.messages[-1] if self.messages else None
        if last and last["role"] == "user":  # previous reply was cancelled before an assistant turn existed
            last["content"] = last["content"] + "\n" + text if isinstance(last["content"], str) \
                else [*last["content"], {"type": "text", "text": text}]
        else:
            self.messages.append({"role": "user", "content": text})
        self.task = asyncio.create_task(self._reply())

    def on_interrupt(self, heard: str) -> None:
        """Caller spoke over the agent; Twilio already stopped audio, we stop generating."""
        self.heard = heard
        self.cancel()

    def cancel(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()

    async def say(self, token: str) -> None:
        self.spoken += len(token)
        await self.send({"type": "text", "token": token, "last": False})

    async def _reply(self) -> None:
        """Run the Claude tool loop for one caller turn, streaming text as it arrives."""
        self.spoken = 0
        try:
            while True:
                async with client().beta.messages.stream(
                    model=MODEL,
                    max_tokens=2048,
                    system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}},
                            {"type": "text", "text": self.context}],
                    tools=tools.SCHEMAS,
                    messages=self.messages,
                    output_config={"effort": EFFORT},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                ) as stream:
                    async for event in stream:
                        if event.type == "text":
                            await self.say(event.text)
                    msg = await stream.get_final_message()
                if msg.stop_reason == "refusal":
                    await self.say("Sorry, I can't help with that one. Anything else about our bikes?")
                    break
                uses = [b for b in msg.content if b.type == "tool_use"]
                results = [await self._tool(b) for b in uses]
                # Assistant turn and its tool results are appended together so a cancel never leaves half a pair.
                self.messages.append({"role": "assistant", "content": msg.content})
                if not uses:
                    break
                self.messages.append({"role": "user", "content": results})
                if self.spoken:
                    await self.say(" ")
        except anthropic.APIError as e:
            print(f"[claude error] {e!r}")
            await self.say("Sorry, I'm having a little trouble. Please hold while I connect you to our team.")
            self.pending = {"action": "transfer", "reason": "agent error"} if os.environ.get("STAFF_PHONE") else {"action": "end"}
        await self.send({"type": "text", "token": "", "last": True})
        if self.pending:
            await asyncio.sleep(min(12, 1 + self.spoken / 14))  # ~14 chars/s: let the goodbye finish playing
            await self.send({"type": "end", "handoffData": json.dumps(self.pending)})

    async def _tool(self, block) -> dict:
        """Run one tool_use block and wrap the outcome as a tool_result."""
        print(f"[tool] {block.name} {json.dumps(block.input, ensure_ascii=False)}")
        try:
            out = await self._control(block.name, block.input) if block.name in tools.CALL_CONTROL \
                else await tools.run(block.name, block.input, self.phone)
            return {"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out, ensure_ascii=False)}
        except Exception as e:  # the model should hear about bad args and recover, not crash the call
            return {"type": "tool_result", "tool_use_id": block.id, "content": repr(e), "is_error": True}

    async def _control(self, name: str, args: dict) -> dict:
        """Tools that act on the call itself rather than on showroom data."""
        if name == "switch_language":
            lang = args["language"]
            await self.send({"type": "language", "ttsLanguage": lang, "transcriptionLanguage": lang})
            return {"now_speaking": tools.LANGUAGES[lang]}
        if name == "transfer_to_staff":
            if not os.environ.get("STAFF_PHONE"):
                return {"error": "No salesperson free right now. Offer a callback and save_lead with the request."}
            self.pending = {"action": "transfer", "reason": args["reason"]}
            return {"ok": True, "say": "Tell the caller you are connecting them to a salesperson now."}
        self.pending = {"action": "end"}
        return {"ok": True}

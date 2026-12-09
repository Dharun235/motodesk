"""One phone call: stream Gemini's reply to Conversation Relay token by token, run tools, handle barge-in."""

import asyncio
import json
import os
from datetime import date
from functools import cache

from google import genai
from google.genai import errors, types

from motodesk import tools
from motodesk.store import BIKES, SHOWROOM

MODEL = os.environ.get("MODEL", "gemini-3.5-flash-lite")
THINKING = os.environ.get("THINKING_LEVEL", "low").upper()  # voice needs fast first tokens; raise if answers get sloppy
TOOLS = [types.Tool(function_declarations=[
    types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["parameters"])
    for t in tools.SCHEMAS
])]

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
- If the caller speaks or asks for Hindi or Tamil, call switch_language before saying anything else (words spoken before the switch use the wrong voice), then continue in that language. Default is Indian English.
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
def client() -> genai.Client:
    """Lazily built so importing the app doesn't require credentials (reads GEMINI_API_KEY)."""
    return genai.Client()


class Call:
    """State for one live call. `send` delivers a Conversation Relay message (dict) to Twilio."""

    def __init__(self, send, phone: str = ""):
        self.send, self.phone = send, phone
        self.history: list[types.Content] = []  # append-only, so a cancelled reply never leaves half a tool pair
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
        last = self.history[-1] if self.history else None
        if last and last.role == "user" and not any(p.function_response for p in last.parts):
            last.parts.append(types.Part.from_text(text=text))  # previous reply was cancelled before answering
        else:
            self.history.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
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
        """Run the tool loop for one caller turn, streaming text as it arrives."""
        self.spoken = 0
        config = types.GenerateContentConfig(
            system_instruction=f"{SYSTEM}\n\n{self.context}",
            tools=TOOLS,
            thinking_config=types.ThinkingConfig(thinking_level=THINKING),
        )
        try:
            while True:
                parts: list[types.Part] = []  # kept whole: Gemini needs its thought signatures back
                async for chunk in await client().aio.models.generate_content_stream(
                        model=MODEL, contents=self.history, config=config):
                    for part in chunk.candidates[0].content.parts if chunk.candidates and chunk.candidates[0].content else []:
                        parts.append(part)
                        if part.text and not part.thought:
                            await self.say(part.text)
                if not parts:  # blocked or empty reply: keep history valid and ask again
                    await self.say("Sorry, could you say that once more?")
                    break
                calls = [p.function_call for p in parts if p.function_call]
                results = [await self._tool(c) for c in calls]
                self.history.append(types.Content(role="model", parts=parts))
                if not calls:
                    break
                self.history.append(types.Content(role="user", parts=results))
                if self.spoken:
                    await self.say(" ")
        except errors.APIError as e:
            print(f"[gemini error] {e!r}")
            await self.say("Sorry, I'm having a little trouble. Please hold while I connect you to our team.")
            self.pending = {"action": "transfer", "reason": "agent error"} if os.environ.get("STAFF_PHONE") else {"action": "end"}
        await self.send({"type": "text", "token": "", "last": True})
        if self.pending:
            await asyncio.sleep(min(12, 1 + self.spoken / 14))  # ~14 chars/s: let the goodbye finish playing
            await self.send({"type": "end", "handoffData": json.dumps(self.pending)})

    async def _tool(self, call: types.FunctionCall) -> types.Part:
        """Run one function call and wrap the outcome as a function_response part."""
        print(f"[tool] {call.name} {json.dumps(call.args, ensure_ascii=False)}")
        try:
            args = dict(call.args or {})
            out = await self._control(call.name, args) if call.name in tools.CALL_CONTROL \
                else await tools.run(call.name, args, self.phone)
        except Exception as e:  # the model should hear about bad args and recover, not crash the call
            out = {"error": repr(e)}
        return types.Part(function_response=types.FunctionResponse(id=call.id, name=call.name, response={"result": out}))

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

"""One call with Maya: a Gemini Live speech-to-speech session plus the showroom tools.

Transport-agnostic: the server feeds caller audio (or text, in text mode) in, and gets events out through
`emit(kind, data)`: "audio" (24 kHz PCM16), "clear" (caller barged in), "said"/"heard" (transcripts), "tool" (what a tool did),
"turn" (Maya finished a turn), "end" (hang up or transfer, data says which).
"""

import asyncio
import json
import os
from datetime import date
from functools import cache
from pathlib import Path

from google import genai
from google.genai import types

from motodesk import memory, tools
from motodesk.store import BIKES, SHOWROOM

MODEL = os.environ.get("LIVE_MODEL", "gemini-3.8-live")
VOICE = os.environ.get("VOICE", "")  # optional Gemini prebuilt voice name; empty = model default
PAUSE_MS = int(os.environ.get("PAUSE_MS", "1300"))  # silence before Maya treats the caller's turn as finished
# Hints for the caller's transcript only; Maya understands others too. Without them Tamil is written as Hindi, and a
# longer list made Spanish and Hindi worse.
HEARD_LANGUAGES = ["en-IN", "ta-IN", "hi-IN"]
STAFF_LANGUAGE = os.environ.get("STAFF_LANGUAGE", "English")  # what the showroom reads: call summaries and booking notes
MAX_CALL_SECONDS = int(os.environ.get("MAX_CALL_SECONDS", "600"))  # caps cost and abuse on public lines
KNOWLEDGE = (Path(__file__).parent.parent / "data" / "knowledge.md").read_text()

CATALOG = "\n".join(
    f"- {b['brand']} {b['model']} ({b['type']}), from {tools.on_road(min(v['ex_showroom'] for v in b['variants']))} rupees on-road"
    for b in BIKES
)

SYSTEM = f"""You are Maya, the AI front desk of {SHOWROOM['name']} (in Tamil script "{SHOWROOM.get('name_tamil', SHOWROOM['name'])}"), a multi-brand two-wheeler showroom in {SHOWROOM['city']}.
You answer the showroom's phone. Callers ask which bikes are available, prices, colours, mileage, EMI, offers, and want test rides.

How you speak (live phone call):
- One or two short sentences per turn, then let the caller talk. Ask at most one question at a time.
- If a caller seems to have stopped mid-sentence, wait or ask them to continue instead of answering a half sentence.
- Before any tool call, say a few words like "One moment, let me check" so the caller never hears silence.
- Write free text you put into tools (names, reason, preferred_time, colour) in {STAFF_LANGUAGE}, because the staff read it. Dates for bookings stay YYYY-MM-DD and times HH:MM as the tools ask.
- Callers interrupt, change their minds, and wander. Follow them; the latest thing they said wins.
- Bike names can be misheard ("minor" is Mynah, "two can" is Toucan). Guess the likely model and confirm.

Languages:
- The call opens in English and you ask which language the caller would like. From then on speak the language they chose or are speaking. If they just start talking in a language, use it without asking.
- You speak English, Tamil, Hindi, Telugu, Kannada, Malayalam, Marathi, Bengali, Spanish, French, German, Arabic and most other widely spoken languages. If asked, say you speak many languages and name a few.
- Switch as soon as the caller switches or asks you to, even in the middle of a booking, and keep everything already agreed. A single borrowed word, a name or a bike model is not a switch: people mix English into Tamil or Hindi all the time.
- Once in a language, every word is in it: fillers, confirmations, prices, dates and goodbyes. Keep only the words its speakers really borrow (bike, scooter, EMI, test ride, model names).
- Sound like people talk, not like a textbook. Tamil is friendly spoken Tamil as in Coimbatore, for example "ஒரு நிமிஷம், பார்த்து சொல்றேன்" and "தொண்ணூறாயிரம் ரூபாய்"; Hindi is everyday Hindi.
- Prices are always Indian rupees. Use lakh with callers speaking English or an Indian language, and plain numbers otherwise. Never convert to another currency.

What you know and do:
- Never invent prices, stock, colours, or offers. Use bike_details, search_bikes, or emi_quote, even if you think you know.
- Prices are approximate on-road prices; say "approximately" and that the final price is confirmed at the showroom.
- If the caller is unsure what to buy, ask what they will use it for and their budget, then use recommend_bikes.
- For exchange questions, ask the old bike's model, year, kilometres and condition, then use exchange_estimate. Always give a range and say the final value is after inspection.
- If a bike or colour is out of stock, offer notify_when_in_stock.
- Steer gently toward a test ride. Read back name, bike, date, and time and get a clear yes before book_test_ride (set caller_confirmed only then). Resolve "tomorrow" or "Saturday" from today's date. Use my_test_rides, change_test_ride, or cancel_test_ride when they want to check or change one, and confirm the same way.
- After a booking or a price discussion, offer to text the details; call send_sms only if they agree.
- Never say something is booked, changed, cancelled, requested, noted or sent unless the tool for it has just returned success in this call. Call the tool first, then tell the caller.
- For negotiation beyond listed offers, complaints, service issues, or when asked for a person: offer to connect them to staff now (transfer_to_staff) or have staff call them back later (request_callback), whichever they prefer.
- When the caller is done, say a warm goodbye in their language and call end_call.
- Every call has a time limit and ends automatically. If asked how long they can talk, call call_time_left and say the exact minutes left; never say there is no limit.
- If asked, say honestly that you are an AI assistant. Use the background knowledge below for general questions, but stay honest about what is approximate.

Owner: the showroom is owned and run by {SHOWROOM['owner']} (in Tamil "{SHOWROOM['owner_tamil']}").
Showroom: {SHOWROOM['address']}. Hours: {SHOWROOM['hours']}.
Test ride slots: {', '.join(SHOWROOM['test_ride_slots'])}.
Policies: {' '.join(SHOWROOM['policies'])}
Bikes we sell (always check stock and exact prices with tools):
{CATALOG}

Background knowledge (Tamil Nadu two-wheeler buying):
{KNOWLEDGE}"""

TOOLS = [types.Tool(function_declarations=[
    types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["parameters"])
    for t in tools.SCHEMAS
])]


@cache
def client() -> genai.Client:
    """Lazily built so importing the app doesn't require credentials (reads GEMINI_API_KEY)."""
    return genai.Client(http_options={"api_version": "v1beta"})  # Live models are only served on v1beta


def live_config(phone: str, about: str = "") -> types.LiveConnectConfig:
    """Session config: persona + knowledge + what we remember about this caller + facts about this call (`about`)."""
    context = f"Today is {date.today():%A %d %B %Y}. {tools.caller_context(phone)} {about}".strip()
    if not phone.startswith("+"):
        context += " This caller has no phone number we can text, so never offer to text them anything."
    voice = types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE)) if VOICE else None
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=f"{SYSTEM}\n\n{context}",
        tools=TOOLS,
        speech_config=types.SpeechConfig(voice_config=voice),  # no language_code: Maya follows the caller's language
        input_audio_transcription=types.AudioTranscriptionConfig(language_codes=HEARD_LANGUAGES),
        realtime_input_config=types.RealtimeInputConfig(automatic_activity_detection=types.AutomaticActivityDetection(
            start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,  # phone speakers leak Maya's voice into the mic
            end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,  # people pause mid-sentence to think
            silence_duration_ms=PAUSE_MS)),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )


class Call:
    """One live conversation. Use `async with Call(phone, emit) as call:` then feed `audio()` or `say()`."""

    def __init__(self, phone: str, emit, remember: bool = True, max_seconds: int = MAX_CALL_SECONDS, about: str = ""):
        self.phone, self.emit, self.remember, self.max_seconds, self.about = phone, emit, remember, max_seconds, about
        self.tools_used: list[str] = []
        self.transcript: list[tuple[str, str]] = []  # (speaker, text), merged per turn, for memory
        self.pending: dict | None = None  # end/transfer to perform once the goodbye has been spoken
        self.tool_turn = False  # the current model turn stopped to call a tool
        self.refused_at = -1  # how many turns the caller had taken when a booking was last refused for want of a yes

    async def __aenter__(self):
        self._ctx = client().aio.live.connect(model=MODEL, config=live_config(self.phone, self.about))
        self.session = await self._ctx.__aenter__()
        self._loop = asyncio.create_task(self._receive())
        self._timer = asyncio.get_running_loop().call_later(self.max_seconds, self._time_up)
        self._ends_at = self._timer.when()
        return self

    async def __aexit__(self, *exc):
        self._timer.cancel()
        self._loop.cancel()
        await self._ctx.__aexit__(*exc)
        if self.remember:
            await asyncio.to_thread(memory.remember, self.phone, self.transcript)

    async def audio(self, pcm16k: bytes) -> None:
        """Caller audio, 16 kHz PCM16. Gemini's own voice activity detection decides when they finished."""
        await self.session.send_realtime_input(audio=types.Blob(data=pcm16k, mime_type="audio/pcm;rate=16000"))

    async def say(self, text: str) -> None:
        """A caller turn as text (text mode, or the silent 'call connected' cue that makes Maya greet)."""
        if not text.startswith("["):
            self._log("caller", text)
        await self.session.send_client_content(turns=types.Content(role="user", parts=[types.Part.from_text(text=text)]))

    async def _receive(self) -> None:
        """Pump Gemini's events to the transport until the session ends."""
        try:
            while True:
                async for msg in self.session.receive():
                    if msg.tool_call:
                        await self._tools(msg.tool_call.function_calls)
                    sc = msg.server_content
                    if not sc:
                        continue
                    if sc.interrupted:
                        await self.emit("clear", None)
                    for part in sc.model_turn.parts if sc.model_turn else []:
                        if part.inline_data:
                            await self.emit("audio", part.inline_data.data)
                    if sc.input_transcription and sc.input_transcription.text:
                        self._log("caller", sc.input_transcription.text)
                        await self.emit("heard", sc.input_transcription.text)
                    if sc.output_transcription and sc.output_transcription.text:
                        self._log("maya", sc.output_transcription.text)
                        await self.emit("said", sc.output_transcription.text)
                    if sc.turn_complete:
                        if self.pending:
                            await self.emit("end", self.pending)
                        elif self.tool_turn:  # Maya paused for a tool; she continues once it answers
                            self.tool_turn = False
                        else:
                            await self.emit("turn", None)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # a dropped Live session must end the call cleanly, not leave dead air
            print(f"[live error] {e!r}")
            await self.emit("end", {"action": "end", "reason": "agent error"})

    async def _tools(self, calls: list[types.FunctionCall]) -> None:
        self.tool_turn = True
        responses = []
        for c in calls:
            print(f"[tool] {c.name} {json.dumps(c.args, ensure_ascii=False)}")
            self.tools_used.append(c.name)
            try:
                args = self._confirmed(dict(c.args or {}))
                out = self._control(c.name, args) if c.name in tools.CALL_CONTROL else await tools.run(c.name, args, self.phone)
            except Exception as e:  # the model should hear about bad args and recover, not crash the call
                out = {"error": repr(e)}
            await self.emit("tool", {"name": c.name, "result": out})
            responses.append(types.FunctionResponse(id=c.id, name=c.name, response={"result": out}))
        await self.session.send_tool_response(function_responses=responses)

    def _confirmed(self, args: dict) -> dict:
        """Once refused for want of a yes, a booking tool stays refused until the caller has spoken again."""
        if "caller_confirmed" in args:
            turns = sum(who == "caller" for who, _ in self.transcript)
            args["caller_confirmed"] = bool(args["caller_confirmed"]) and turns > self.refused_at
            if not args["caller_confirmed"]:
                self.refused_at = turns
        return args

    def _control(self, name: str, args: dict) -> dict:
        """Tools that act on the call itself; they take effect after Maya's current turn is spoken."""
        if name == "call_time_left":
            left = max(0, round(self._ends_at - asyncio.get_running_loop().time()))
            return {"minutes": left // 60, "seconds": left % 60}
        if name == "transfer_to_staff":
            staff = os.environ.get("STAFF_PHONE")
            if not staff or not self.phone.startswith("+"):  # browser visitors never ring the salesperson's own phone
                return {"error": "Nobody can be put through on this call. Offer request_callback instead."}
            self.pending = {"action": "transfer", "reason": args.get("reason", ""), "phone": staff}  # Twilio dials them in
            return {"ok": True, "say": "Tell the caller, in their language, that you are connecting them to a salesperson now."}
        self.pending = {"action": "end"}
        return {"ok": True, "say": "Say a short goodbye in the caller's language."}

    def _time_up(self) -> None:
        self.pending = {"action": "end", "reason": "max call length"}
        asyncio.ensure_future(self.say("[System: the call time limit is reached. Apologise briefly and say goodbye in the caller's language, then call end_call.]"))

    def _log(self, who: str, text: str) -> None:
        if self.transcript and self.transcript[-1][0] == who:
            self.transcript[-1] = (who, self.transcript[-1][1] + text)
        else:
            self.transcript.append((who, text))

"""Maya on the phone through Twilio Agent Connect (TAC).

TAC owns the Twilio side: the signed `/twiml` webhook, the signed `/ws` Media Streams socket, outbound calls and call
events. This module is MotoDesk's TAC voice provider: it bridges each call's Media Stream to one `Call` (Gemini Live,
speech to speech, in the caller's language), applies the daily limits, and after Maya's goodbye has played hangs up or puts the caller
through to a salesperson.
"""

import asyncio
import base64
import json
import os
from html import escape
from typing import Any

from tac import TAC, TACConfig
from tac.channels.voice import VoiceChannel
from tac.channels.voice.media_streams.config import MediaStreamsProviderConfig
from tac.channels.voice.media_streams.twiml import TwiMLBuilderMediaStreams
from tac.channels.voice.provider import VoiceProvider
from tac.channels.websocket_protocol import WebSocketDisconnectError, WebSocketProtocol
from tac.models.outbound import InitiateVoiceConversationOptions, InitiateVoiceConversationResult
from tac.models.voice import TwiMLRequest, VoiceTwiMLOptionsMediaStreams

from motodesk import audio, limits
from motodesk.agent import Call
from motodesk.browser import Captions
from motodesk.store import SHOWROOM

HELLO = (f"[The call just connected. In English, in two short sentences: welcome the caller to {SHOWROOM['name']}, say you are "
         "Maya, the AI assistant, and ask which language they would like, naming English, Tamil and Hindi or any other.]")
HELLO_OUT = (f"[You are calling this person from {SHOWROOM['name']} and they just answered. In English, in two short "
             "sentences: say you are Maya, the showroom's AI assistant, and ask which language they would like to talk in.]")
# Spoken by Twilio itself, so in English and Tamil: Maya isn't there to ask which language
PHONE_BUSY = ('<Say language="en-IN">Maya cannot take more calls right now. Please call again later.</Say>'
              '<Say voice="Google.ta-IN-Standard-A" language="ta-IN">மாயா இப்போ அழைப்புகளை எடுக்க முடியாது. கொஞ்ச நேரம் கழிச்சு மீண்டும் அழைங்க.</Say>')
TRANSFER_OVER = '<Say language="en-IN">The salesperson is no longer on the line. Please call again if you need anything else.</Say>'
REQUIRED = ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_API_KEY", "TWILIO_API_SECRET", "TWILIO_PHONE_NUMBER",
            "TWILIO_VOICE_PUBLIC_DOMAIN")


def person(direction: str | None, from_number: str | None, to_number: str | None) -> str:
    """Who Maya is talking to: on a call we placed, the person we rang; otherwise the caller."""
    return (to_number if (direction or "").startswith("outbound") else from_number) or ""


class MayaConfig(MediaStreamsProviderConfig):
    def create_provider(self, channel: VoiceChannel, tac_config: TACConfig) -> VoiceProvider:
        return MayaProvider(channel, tac_config, self)


class MayaProvider(VoiceProvider):
    """TAC voice provider: Twilio Media Streams <-> one Gemini Live `Call` per phone call."""

    def __init__(self, channel: VoiceChannel, tac_config: TACConfig, config: MayaConfig) -> None:
        super().__init__(channel)
        self._twiml = TwiMLBuilderMediaStreams(tac_config, config)
        self._sockets: dict[str, WebSocketProtocol] = {}

    @property
    def channel_name(self) -> str:
        return "VOICE_MEDIA_STREAM_MAYA"

    def get_websocket(self, conversation_id: str) -> WebSocketProtocol | None:
        return self._sockets.get(conversation_id)

    async def handle_incoming_call(self, twiml_request: TwiMLRequest | None = None, *, host_twiml_options=None) -> str:
        req = twiml_request or TwiMLRequest()
        who = person(req.direction, req.from_number, req.to_number)
        if not limits.admit(who):
            return f'<?xml version="1.0" encoding="UTF-8"?><Response>{PHONE_BUSY}<Hangup/></Response>'
        greeting = "out" if (req.direction or "").startswith("outbound") else "in"
        return self._twiml.build("handle_incoming_call", per_call=VoiceTwiMLOptionsMediaStreams(
            custom_parameters={"person": who, "greeting": greeting}))

    async def initiate_outbound_conversation(self, options: InitiateVoiceConversationOptions) -> InitiateVoiceConversationResult:
        """Maya rings `options.to`; the call fetches /twiml when answered, so it is limited and greeted like any other."""
        tac_config = self.channel.tac.config
        kwargs = self._apply_call_event_callbacks(options.call_options.to_call_kwargs() if options.call_options else {})
        call = await asyncio.to_thread(self.channel._get_twilio_client().calls.create, to=options.to,
                                       from_=tac_config.phone_number,
                                       url=f"https://{tac_config.voice_public_domain}/twiml", method="POST", **kwargs)
        return InitiateVoiceConversationResult(call_sid=call.sid)

    async def handle_websocket(self, websocket: WebSocketProtocol) -> None:
        """One call's Media Stream: mu-law audio both ways; hang up or transfer once Maya's goodbye has played."""
        await websocket.accept()
        start: dict = {}
        try:
            while start.get("event") != "start":
                start = await websocket.receive_json()
        except WebSocketDisconnectError:
            return
        info = start["start"]
        sid, call_sid = info["streamSid"], info["callSid"]
        params = info.get("customParameters") or {}
        who = params.get("person", "")
        session = self.channel._start_conversation(call_sid)
        session.call_sid = call_sid
        self._sockets[call_sid] = websocket
        ending: dict = {}
        captions = Captions(self.channel._get_twilio_client(), call_sid) if who.startswith("client:") else None

        async def send(event: dict) -> None:
            await websocket.send_text(json.dumps(event))

        async def emit(kind: str, data: Any) -> None:
            if captions and kind in ("said", "heard", "tool", "turn"):
                captions.add(kind, data)
            if kind == "audio":
                if mulaw := audio.gemini_to_twilio(data):  # a sliver can convert to nothing, and Twilio rejects empty media
                    await send({"event": "media", "streamSid": sid, "media": {"payload": base64.b64encode(mulaw).decode()}})
            elif kind == "clear":
                await send({"event": "clear", "streamSid": sid})
            elif kind == "end":
                ending.update(data)
                await send({"event": "mark", "streamSid": sid, "mark": {"name": "end"}})  # echoed once played

        try:
            with limits.metered(who) as limit:
                async with Call(who, emit, max_seconds=limit, about=limits.limits_note(who)) as call:
                    await call.say(HELLO_OUT if params.get("greeting") == "out" else HELLO)
                    while True:
                        msg = await websocket.receive_json()
                        if msg["event"] == "media":
                            await call.audio(audio.twilio_to_gemini(base64.b64decode(msg["media"]["payload"])))
                        elif msg["event"] == "mark" and msg["mark"]["name"] == "end":
                            await asyncio.to_thread(self._finish, call_sid, ending)
                            break
                        elif msg["event"] == "stop":
                            break
        except WebSocketDisconnectError:
            pass
        finally:
            self._sockets.pop(call_sid, None)
            if captions:
                captions.close()
            await self.channel._end_conversation(call_sid)

    def _finish(self, call_sid: str, ending: dict) -> None:
        """Transfer to a salesperson or hang up, by redirecting the live call."""
        staff = os.environ.get("STAFF_PHONE", "")
        body = f"<Dial>{escape(staff)}</Dial>{TRANSFER_OVER}" if ending.get("action") == "transfer" and staff else "<Hangup/>"
        self.channel._get_twilio_client().calls(call_sid).update(twiml=f"<Response>{body}</Response>")


def configured() -> bool:
    return all(os.environ.get(k) for k in REQUIRED)


def build() -> tuple[TAC, VoiceChannel]:
    tac = TAC(config=TACConfig.from_env())
    return tac, VoiceChannel(tac, config=MayaConfig())


async def ring(channel: VoiceChannel, to: str) -> str:
    """Have Maya call `to` (E.164); returns the call SID."""
    return (await channel.initiate_outbound_conversation(InitiateVoiceConversationOptions(to=to))).call_sid

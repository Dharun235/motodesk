"""Calls from a web page: the Twilio Voice JavaScript SDK dials Maya's TwiML app, so no phone number is needed.

A signed-in visitor gets a short-lived Twilio access token. The call then reaches /twiml like any phone call, with
the caller shown as `client:web-…`, so the same limits, greeting and caller memory apply. During the call, `Captions`
sends what is said and booked back to the page as Voice SDK call messages.
"""

import asyncio
import json
import os
import re
import secrets
from functools import cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from twilio.base.exceptions import TwilioException
from twilio.jwt.access_token import AccessToken
from twilio.jwt.access_token.grants import VoiceGrant

from motodesk import auth

APP_NAME = "MotoDesk browser calls"
COOKIE = "maya_caller"  # one id per browser, so Maya remembers a returning visitor and the daily limits hold
TOKEN_SECONDS = 900  # longer than the longest call
CAPTION_GAP = 0.4  # seconds between caption messages; words arriving faster are sent together

router = APIRouter()


def point_app(client, host: str) -> str:
    """Create or update the TwiML app that browser calls dial, so it posts to https://host/twiml; returns its SID."""
    url = {"voice_url": f"https://{host}/twiml", "voice_method": "POST"}
    if apps := client.applications.list(friendly_name=APP_NAME, limit=1):
        return apps[0].update(**url).sid
    return client.applications.create(friendly_name=APP_NAME, **url).sid


@cache
def app_sid() -> str:
    """The TwiML app's SID, looked up once by name (`motodesk-phone point` creates it)."""
    from twilio.rest import Client

    client = Client(os.environ["TWILIO_API_KEY"], os.environ["TWILIO_API_SECRET"], os.environ["TWILIO_ACCOUNT_SID"])
    apps = client.applications.list(friendly_name=APP_NAME, limit=1)
    if not apps:
        raise LookupError("no TwiML app: run `motodesk-phone point`")
    return apps[0].sid


@router.post("/talk/token", dependencies=[Depends(auth.require("talk"))])
async def token(request: Request, response: Response) -> dict:
    """An access token that can only call Maya."""
    try:
        sid = await asyncio.to_thread(app_sid)
    except (LookupError, TwilioException) as e:
        print(f"[talk] {e!r}")
        raise HTTPException(503) from e
    caller = request.cookies.get(COOKIE, "")
    if not re.fullmatch(r"web-[0-9a-f]{16}", caller):
        caller = f"web-{secrets.token_hex(8)}"
    jwt = AccessToken(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_API_KEY"], os.environ["TWILIO_API_SECRET"],
                      identity=caller, ttl=TOKEN_SECONDS)
    jwt.add_grant(VoiceGrant(outgoing_application_sid=sid, incoming_allow=False))
    auth.set_cookie(request, response, COOKIE, caller, 180 * 86400)
    return {"token": jwt.to_jwt()}


class Captions:
    """Sends a browser caller the conversation as it happens, in order, without ever holding up the audio."""

    def __init__(self, twilio_client, call_sid: str) -> None:
        self._messages = twilio_client.calls(call_sid).user_defined_messages
        self._queue: asyncio.Queue = asyncio.Queue()
        self._sender = asyncio.create_task(self._send())

    def add(self, kind: str, data) -> None:
        self._queue.put_nowait({"kind": kind, "data": data})

    def close(self) -> None:
        self._sender.cancel()

    async def _send(self) -> None:
        while True:
            batch = [await self._queue.get()]
            await asyncio.sleep(CAPTION_GAP)
            while not self._queue.empty():
                item = self._queue.get_nowait()
                if item["kind"] == batch[-1]["kind"] and isinstance(item["data"], str):
                    batch[-1]["data"] += item["data"]
                else:
                    batch.append(item)
            try:
                content = json.dumps({"captions": batch})  # an object, not a list, and ASCII-escaped: Twilio rejects others
                await asyncio.to_thread(self._messages.create, content=content)
            except Exception as e:  # captions are an extra: the call goes on without them
                print(f"[captions] {e!r}")

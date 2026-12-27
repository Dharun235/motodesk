"""Calls from a web page: the Twilio Voice JavaScript SDK dials Maya's TwiML app, so no phone number is needed.

The page asks for TALK_PASSWORD and gets a short-lived Twilio access token. The call then reaches /twiml like any
phone call, with the caller shown as `client:web-…`, so the same limits, greeting and caller memory apply.
"""

import asyncio
import os
import re
import secrets
from functools import cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from twilio.base.exceptions import TwilioException
from twilio.jwt.access_token import AccessToken
from twilio.jwt.access_token.grants import VoiceGrant

APP_NAME = "MotoDesk browser calls"
COOKIE = "maya_caller"  # one id per browser, so Maya remembers a returning visitor and the daily limits hold
TOKEN_SECONDS = 900  # longer than the longest call
WRONG_PASSWORD_DELAY = 1.0  # slows down guessing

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


def enabled() -> bool:
    return bool(os.environ.get("TALK_PASSWORD"))


class Login(BaseModel):
    password: str


@router.get("/talk")
def page() -> FileResponse:
    """The call page."""
    if not enabled():
        raise HTTPException(404)
    return FileResponse(Path(__file__).parent / "web" / "talk.html")


@router.post("/talk/token")
async def token(login: Login, request: Request, response: Response) -> dict:
    """Swap the page password for an access token that can only call Maya."""
    if not enabled():
        raise HTTPException(404)
    if not secrets.compare_digest(login.password.encode(), os.environ["TALK_PASSWORD"].encode()):
        await asyncio.sleep(WRONG_PASSWORD_DELAY)
        raise HTTPException(401)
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
    response.set_cookie(COOKIE, caller, max_age=180 * 86400, httponly=True, samesite="strict",
                        secure=request.headers.get("X-Forwarded-Proto", request.url.scheme) == "https")
    return {"token": jwt.to_jwt()}

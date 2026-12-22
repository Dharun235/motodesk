"""MotoDesk's HTTP surface: the Twilio phone line (webhook + Media Streams socket) and the owner dashboard.

A caller dials the Twilio number; Twilio posts to /voice, which connects the call's audio to /stream, where Maya
(one `Call`, Gemini Live) talks with them. Bookings and call summaries show on /leads and in the Google Sheet.
"""

import asyncio
import base64
import os
import secrets
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from html import escape
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import HTMLResponse, Response  # noqa: E402
from fastapi.security import HTTPBasic, HTTPBasicCredentials  # noqa: E402
from twilio.request_validator import RequestValidator  # noqa: E402

from motodesk import audio, sheets  # noqa: E402
from motodesk.agent import MAX_CALL_SECONDS, Call  # noqa: E402
from motodesk.store import SHOWROOM, rows  # noqa: E402

STAFF_PHONE = os.environ.get("STAFF_PHONE", "")
HELLO = (f"[The call just connected. Greet the caller warmly in one short Tamil sentence: welcome to {SHOWROOM['name']}, "
         "you are Maya, the AI assistant, and ask which bike they are looking for.]")
PHONE_BUSY = "மாயா இப்போ அழைப்புகளை எடுக்க முடியாது. கொஞ்ச நேரம் கழிச்சு மீண்டும் அழைங்க."  # spoken by Twilio, then it hangs up
CALLS_PER_DAY = int(os.environ.get("CALLS_PER_DAY", "10"))  # per caller
PERSON_MINUTES = int(os.environ.get("PERSON_MINUTES", "20"))  # per caller per day, so one caller can't use everyone's time
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT_CALLS", "3"))
DAILY_MINUTES = int(os.environ.get("DAILY_MINUTES", "120"))  # all callers; caps Gemini free-tier use and Twilio spend
RESET_TZ = ZoneInfo("America/Los_Angeles")  # Gemini free-tier limits reset at midnight Pacific; ours follow
calls_today: Counter = Counter()  # (quota day, caller) -> calls started
seconds_used: Counter = Counter()  # quota day -> seconds of talk, all callers
person_seconds: Counter = Counter()  # (quota day, caller) -> seconds of talk
live_calls = 0  # counters live in memory: a restart (rare with the keep-alive ping) resets them

app = FastAPI(title="MotoDesk")


@app.get("/health")
def health() -> dict:
    """For the host's health check and a keep-alive ping (free hosts sleep after 15 idle minutes)."""
    return {"ok": True, "sheets": sheets.book() is not None, "phone": bool(os.environ.get("TWILIO_PHONE_NUMBER")),
            "staff_phone": bool(STAFF_PHONE)}


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    """What someone opening the server's address sees: the number to call."""
    number = escape(os.environ.get("TWILIO_PHONE_NUMBER", ""))
    return (f"<html lang=ta><head><meta name=viewport content='width=device-width'><title>{escape(SHOWROOM['name'])}</title></head>"
            f"<body style='font-family:sans-serif;margin:2em'><h1>{escape(SHOWROOM.get('name_tamil', SHOWROOM['name']))}</h1>"
            + (f"<p>மாயாவிடம் பேச அழையுங்கள்: <a href='tel:{number}'>{number}</a></p>" if number else "<p>தொலைபேசி எண் விரைவில்.</p>")
            + "</body></html>")


# --- Limits (per caller and in total, per day) ---

def quota_day():
    return datetime.now(RESET_TZ).date()


def seconds_left() -> int:
    return max(0, int(DAILY_MINUTES * 60 - seconds_used[quota_day()]))


def person_seconds_left(who: str) -> int:
    return max(0, int(PERSON_MINUTES * 60 - person_seconds[(quota_day(), who)]))


def admit(who: str) -> bool:
    """True, and the call is counted, if this caller may talk to Maya now."""
    key = (quota_day(), who)
    if live_calls >= MAX_CONCURRENT or seconds_left() < 30 or person_seconds_left(who) < 30 or calls_today[key] >= CALLS_PER_DAY:
        return False
    calls_today[key] += 1
    return True


@contextmanager
def metered(who: str):
    """Count a live call and book its talk time against today's budgets; yields the call's time limit in seconds."""
    global live_calls
    live_calls += 1
    started, day = datetime.now(RESET_TZ), quota_day()
    try:
        yield min(MAX_CALL_SECONDS, seconds_left(), person_seconds_left(who))
    finally:
        live_calls -= 1
        talked = (datetime.now(RESET_TZ) - started).total_seconds()
        seconds_used[day] += talked
        person_seconds[(day, who)] += talked


def limits_note(who: str) -> str:
    """The daily limits, so Maya answers questions about them from facts, not guesses."""
    reset = datetime.combine(quota_day() + timedelta(days=1), time(), RESET_TZ).astimezone(ZoneInfo("Asia/Kolkata"))
    return (f"Call limits: each caller gets {PERSON_MINUTES} minutes of talk and {CALLS_PER_DAY} calls a day, and one call lasts "
            f"at most {MAX_CALL_SECONDS // 60} minutes. This caller has {max(0, CALLS_PER_DAY - calls_today[(quota_day(), who)])} "
            f"calls left today after this one. Limits reset daily at {reset:%-I:%M %p} India time.")


# --- Phone line via Twilio Media Streams ---

def twilio_signed(url: str, params: dict, signature: str) -> bool:
    """Check X-Twilio-Signature. Skipped (True) when no auth token is configured, i.e. local dev."""
    token = os.environ.get("TWILIO_AUTH_TOKEN")
    return not token or RequestValidator(token).validate(url, params, signature or "")


async def verify_http(request: Request) -> dict:
    """Reject webhooks not signed by Twilio; return the form params."""
    params = dict(await request.form())
    url = f"https://{request.headers['host']}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    if not twilio_signed(url, params, request.headers.get("x-twilio-signature", "")):
        raise HTTPException(403, "bad signature")
    return params


def twiml(body: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>', media_type="text/xml")


@app.post("/voice")
async def voice(request: Request, params: dict = Depends(verify_http)) -> Response:
    """Incoming phone call: stream its audio to our /stream socket, unless today's limits are used up."""
    # Maya calling out (motodesk-phone call): the person is the one we rang, not our own number
    caller = params.get("To", "") if params.get("Direction", "").startswith("outbound") else params.get("From", "")
    if not admit(caller):
        return twiml(f'<Say voice="Google.ta-IN-Standard-A" language="ta-IN">{PHONE_BUSY}</Say><Hangup/>')
    host = request.headers["host"]  # the tunnel/deployment hostname Twilio dialled, so no URL config is needed
    return twiml(f'<Connect><Stream url="wss://{host}/stream">'
                 f'<Parameter name="from" value="{escape(caller)}"/></Stream></Connect>')


@app.websocket("/stream")
async def stream(ws: WebSocket) -> None:
    """Twilio Media Streams socket: mu-law audio both ways; hang up or transfer after Maya's goodbye plays."""
    if not twilio_signed(f"wss://{ws.headers['host']}/stream", {}, ws.headers.get("x-twilio-signature", "")):
        await ws.close(code=1008)
        return
    await ws.accept()
    start = {}
    while start.get("event") != "start":
        start = await ws.receive_json()
    sid, call_sid = start["start"]["streamSid"], start["start"]["callSid"]
    ending: dict = {}

    async def emit(kind: str, data) -> None:
        if kind == "audio":
            await ws.send_json({"event": "media", "streamSid": sid, "media": {"payload": base64.b64encode(audio.gemini_to_twilio(data)).decode()}})
        elif kind == "clear":
            await ws.send_json({"event": "clear", "streamSid": sid})
        elif kind == "end":
            ending.update(data)
            await ws.send_json({"event": "mark", "streamSid": sid, "mark": {"name": "end"}})  # echoed once the goodbye has played

    caller = start["start"].get("customParameters", {}).get("from", "")
    try:
        with metered(caller) as limit:
            await _phone(ws, caller, call_sid, limit, emit, ending)
    except WebSocketDisconnect:
        pass


async def _phone(ws: WebSocket, caller: str, call_sid: str, limit: int, emit, ending: dict) -> None:
    """One phone call with Maya; ends when Twilio stops the stream or Maya's goodbye has played."""
    async with Call(caller, emit, max_seconds=limit, about=limits_note(caller)) as call:
        await call.say(HELLO)
        while True:
            msg = await ws.receive_json()
            if msg["event"] == "media":
                await call.audio(audio.twilio_to_gemini(base64.b64decode(msg["media"]["payload"])))
            elif msg["event"] == "mark" and msg["mark"]["name"] == "end":
                await asyncio.to_thread(_finish, call_sid, ending)
                break
            elif msg["event"] == "stop":
                break


def _finish(call_sid: str, ending: dict) -> None:
    """Transfer to a salesperson or hang up, by redirecting the live call."""
    from twilio.rest import Client
    body = f"<Dial>{escape(STAFF_PHONE)}</Dial>" if ending.get("action") == "transfer" and STAFF_PHONE else "<Hangup/>"
    Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]).calls(call_sid).update(twiml=f"<Response>{body}</Response>")


# --- Owner dashboard ---

basic = HTTPBasic()


def owner(creds: HTTPBasicCredentials = Depends(basic)) -> None:
    """Basic auth with DASHBOARD_PASSWORD (any username); the dashboard is off while it is unset."""
    password = os.environ.get("DASHBOARD_PASSWORD", "")
    if not password or not secrets.compare_digest(creds.password, password):
        raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})


@app.get("/leads", response_class=HTMLResponse)
def leads(_: None = Depends(owner)) -> str:
    """Owner dashboard: test rides, callbacks, waitlist, call summaries."""

    def table(title: str, data: list[dict]) -> str:
        if not data:
            return f"<h2>{title}</h2><p>இன்னும் எதுவும் இல்லை.</p>"
        head = "".join(f"<th>{escape(sheets.HEADERS.get(k, k))}</th>" for k in data[0])
        body = "".join("<tr>" + "".join(f"<td>{escape(str(sheets._out(k, v) or ''))}</td>" for k, v in r.items()) + "</tr>" for r in data)
        return f"<h2>{title}</h2><table><tr>{head}</tr>{body}</table>"

    return (f"<html lang=ta><head><title>{SHOWROOM['name']} வாடிக்கையாளர்கள்</title><style>body{{font-family:sans-serif;margin:2em}}"
            "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}</style></head><body>"
            f"<h1>{escape(SHOWROOM.get('name_tamil', SHOWROOM['name']))}</h1>"            + table("டெஸ்ட் ரைடுகள்", rows("SELECT * FROM test_rides ORDER BY date, slot"))
            + table("திரும்ப அழைக்க வேண்டியவர்கள்", rows("SELECT id, ts, name, contact, reason, preferred_time FROM callbacks ORDER BY id DESC"))
            + table("ஸ்டாக் காத்திருப்பு", rows("SELECT id, ts, name, contact, bike_id, colour FROM waitlist ORDER BY id DESC"))
            + table("அழைப்புகள்", rows("SELECT id, ts, phone, name, temperature, interest, budget, summary, follow_up FROM calls ORDER BY id DESC"))
            + "</body></html>")

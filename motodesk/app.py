"""HTTP + WebSocket entry points: browser talk page, Twilio phone line (Media Streams), and the owner dashboard.

Both transports feed the same `Call`: the browser sends 16 kHz PCM directly (free); Twilio sends 8 kHz mu-law.
"""

import asyncio
import base64
import json
import os
import secrets
from collections import Counter
from datetime import datetime, time, timedelta
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, Response  # noqa: E402
from fastapi.security import HTTPBasic, HTTPBasicCredentials  # noqa: E402
from twilio.request_validator import RequestValidator  # noqa: E402

from motodesk import audio, sheets  # noqa: E402
from motodesk.agent import MAX_CALL_SECONDS, Call  # noqa: E402
from motodesk.store import SHOWROOM, rows  # noqa: E402

STAFF_PHONE = os.environ.get("STAFF_PHONE", "")
HELLO = (f"[The call just connected. Greet the caller warmly in one sentence: welcome to {SHOWROOM['name']}, "
         "you are Maya, the AI assistant, and ask which bike they are looking for.]")
PAGE = Path(__file__).parent / "web" / "index.html"
CALLS_PER_DAY = int(os.environ.get("CALLS_PER_DAY", "10"))  # per visitor IP: keeps a public demo inside free quotas
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT_CALLS", "3"))
DAILY_MINUTES = int(os.environ.get("DAILY_MINUTES", "120"))  # site-wide talk time; Gemini doesn't expose its own quota
RESET_TZ = ZoneInfo("America/Los_Angeles")  # Gemini free-tier limits reset at midnight Pacific; ours follow
calls_today: Counter = Counter()  # (quota day, ip) -> calls started
seconds_used: Counter = Counter()  # quota day -> seconds of talk
live_calls = 0  # counters live in memory: a restart (rare with the keep-alive ping) resets them

app = FastAPI(title="MotoDesk")


@app.get("/health")
def health() -> dict:
    """For the host's health check and a keep-alive ping (free hosts sleep after 15 idle minutes)."""
    return {"ok": True, "sheets": sheets.book() is not None}


@app.get("/")
def page() -> FileResponse:
    """The 'Talk to Maya' page: a free voice channel from any browser."""
    return FileResponse(PAGE)


@app.websocket("/talk")
async def talk(ws: WebSocket) -> None:
    """Browser call: binary frames are 16 kHz PCM in / 24 kHz PCM out; text frames are JSON events."""
    global live_calls
    await ws.accept()
    if busy := admit(client_ip(ws)):
        await ws.send_json({"type": "busy", "data": busy})
        await ws.close()
        return
    live_calls += 1
    started, day = datetime.now(RESET_TZ), quota_day()
    limit = min(MAX_CALL_SECONDS, seconds_left())
    await ws.send_json({"type": "limit", "data": limit})
    visitor = ws.query_params.get("id", "")[:40]
    done = asyncio.Event()

    async def emit(kind: str, data) -> None:
        if kind == "audio":
            await ws.send_bytes(data)
        else:
            await ws.send_json({"type": kind, "data": data})
        if kind == "end":
            done.set()

    try:
        async with Call(f"web:{visitor}" if visitor else "web", emit, max_seconds=limit) as call:
            await call.say(HELLO)
            reader = asyncio.create_task(_browser_reader(ws, call))
            await asyncio.wait([reader, asyncio.create_task(done.wait())], return_when=asyncio.FIRST_COMPLETED)
            reader.cancel()
    except WebSocketDisconnect:
        pass
    finally:
        live_calls -= 1
        seconds_used[day] += (datetime.now(RESET_TZ) - started).total_seconds()


def client_ip(conn: Request | WebSocket) -> str:
    """The visitor's real IP behind a tunnel or host proxy, so per-visitor limits aren't shared by everyone."""
    h = conn.headers
    return h.get("cf-connecting-ip") or h.get("x-forwarded-for", "").split(",")[0].strip() or (conn.client.host if conn.client else "")


def quota_day():
    return datetime.now(RESET_TZ).date()


def seconds_left() -> int:
    return max(0, int(DAILY_MINUTES * 60 - seconds_used[quota_day()]))


def admit(ip: str) -> str | None:
    """None if this visitor may start a call now, else the reason shown to them."""
    if live_calls >= MAX_CONCURRENT:
        return "Maya is on other calls right now. Please try again in a minute."
    if seconds_left() < 30:
        return "Today's talk time is used up. It resets at the time shown below."
    key = (quota_day(), ip)
    if calls_today[key] >= CALLS_PER_DAY:
        return "You have used today's calls. Please try again after the reset time shown below."
    calls_today[key] += 1
    return None


@app.get("/quota")
def quota(request: Request) -> dict:
    """What the page shows: share of today's talk time left, this visitor's calls left, and when both reset."""
    reset = datetime.combine(quota_day() + timedelta(days=1), time(), RESET_TZ)
    left = seconds_left()
    return {"percent_left": round(100 * left / (DAILY_MINUTES * 60)), "minutes_left": left // 60,
            "calls_left": max(0, CALLS_PER_DAY - calls_today[(quota_day(), client_ip(request))]),
            "max_call_minutes": MAX_CALL_SECONDS // 60, "resets_at": reset.isoformat()}


async def _browser_reader(ws: WebSocket, call: Call) -> None:
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return
        if msg.get("bytes"):
            await call.audio(msg["bytes"])
        elif msg.get("text"):
            await call.say(json.loads(msg["text"])["text"])  # typed message from the page


# --- Phone line via Twilio Media Streams (needs a Twilio number; same brain as the browser) ---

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
    """Incoming phone call: stream its audio to our /stream socket."""
    host = request.headers["host"]  # the tunnel/deployment hostname Twilio dialled, so no URL config is needed
    return twiml(f'<Connect><Stream url="wss://{host}/stream">'
                 f'<Parameter name="from" value="{escape(params.get("From", ""))}"/></Stream></Connect>')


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

    try:
        async with Call(start["start"].get("customParameters", {}).get("from", ""), emit) as call:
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
    except WebSocketDisconnect:
        pass


def _finish(call_sid: str, ending: dict) -> None:
    """Transfer to a salesperson or hang up, by redirecting the live call."""
    from twilio.rest import Client
    body = f"<Dial>{escape(STAFF_PHONE)}</Dial>" if ending.get("action") == "transfer" and STAFF_PHONE else "<Hangup/>"
    Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]).calls(call_sid).update(twiml=f"<Response>{body}</Response>")


# --- Owner dashboard ---

basic = HTTPBasic()


@app.get("/leads", response_class=HTMLResponse)
def leads(creds: HTTPBasicCredentials = Depends(basic)) -> str:
    """Owner dashboard: call summaries and test rides. Basic auth with DASHBOARD_PASSWORD."""
    password = os.environ.get("DASHBOARD_PASSWORD", "")
    if not password or not secrets.compare_digest(creds.password, password):
        raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})

    def table(title: str, data: list[dict]) -> str:
        if not data:
            return f"<h2>{title}</h2><p>None yet.</p>"
        head = "".join(f"<th>{escape(k)}</th>" for k in data[0])
        body = "".join("<tr>" + "".join(f"<td>{escape(str(v or ''))}</td>" for v in r.values()) + "</tr>" for r in data)
        return f"<h2>{title}</h2><table><tr>{head}</tr>{body}</table>"

    return (f"<html><head><title>{SHOWROOM['name']} leads</title><style>body{{font-family:sans-serif;margin:2em}}"
            "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}</style></head><body>"
            f"<h1>{escape(SHOWROOM['name'])}</h1>"
            + table("Test rides", rows("SELECT * FROM test_rides ORDER BY date, slot"))
            + table("Callback requests", rows("SELECT id, ts, name, contact, reason, preferred_time FROM callbacks ORDER BY id DESC"))
            + table("Waitlist", rows("SELECT id, ts, name, contact, bike_id, colour FROM waitlist ORDER BY id DESC"))
            + table("Calls", rows("SELECT id, ts, phone, name, temperature, interest, budget, summary, follow_up FROM calls ORDER BY id DESC"))
            + "</body></html>")

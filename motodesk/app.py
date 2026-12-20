"""HTTP + WebSocket entry points: browser talk page, Twilio phone line (Media Streams), and the owner dashboard.

Both transports feed the same `Call`: the browser sends 16 kHz PCM directly (free); Twilio sends 8 kHz mu-law.
"""

import asyncio
import base64
import json
import os
import secrets
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from html import escape
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, Response  # noqa: E402
from fastapi.security import HTTPBasic, HTTPBasicCredentials  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from twilio.request_validator import RequestValidator  # noqa: E402

from motodesk import accounts, audio, sheets  # noqa: E402
from motodesk.agent import MAX_CALL_SECONDS, Call  # noqa: E402
from motodesk.store import BIKES, SHOWROOM, rows  # noqa: E402
from motodesk.tools import _today, on_road  # noqa: E402

STAFF_PHONE = os.environ.get("STAFF_PHONE", "")
BIKE_NAMES = {b["id"]: f"{b['brand']} {b['model']}" for b in BIKES}
HELLO = (f"[The call just connected. Greet the caller warmly in one short Tamil sentence: welcome to {SHOWROOM['name']}, "
         "you are Maya, the AI assistant, and ask which bike they are looking for.]")
PHONE_BUSY = "மாயா இப்போ அழைப்புகளை எடுக்க முடியாது. கொஞ்ச நேரம் கழிச்சு மீண்டும் அழைங்க."  # spoken by Twilio, then it hangs up
PAGE = Path(__file__).parent / "web" / "index.html"
CALLS_PER_DAY = int(os.environ.get("CALLS_PER_DAY", "10"))  # per person: keeps a public demo inside free quotas
PERSON_MINUTES = int(os.environ.get("PERSON_MINUTES", "20"))  # per person per day, so one caller can't use everyone's time
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT_CALLS", "3"))
DAILY_MINUTES = int(os.environ.get("DAILY_MINUTES", "120"))  # site-wide talk time; Gemini doesn't expose its own quota
RESET_TZ = ZoneInfo("America/Los_Angeles")  # Gemini free-tier limits reset at midnight Pacific; ours follow
calls_today: Counter = Counter()  # (quota day, person) -> calls started
seconds_used: Counter = Counter()  # quota day -> seconds of talk, whole site
person_seconds: Counter = Counter()  # (quota day, person) -> seconds of talk
login_failures: Counter = Counter()  # (quota day, ip) -> failed logins, to stop password guessing
live_calls = 0  # counters live in memory: a restart (rare with the keep-alive ping) resets them

app = FastAPI(title="MotoDesk")
PHOTOS = Path(__file__).parent / "web" / "photos"  # showroom photos; the first (by name) is the page header
app.mount("/photos", StaticFiles(directory=PHOTOS), name="photos")


@app.get("/health")
def health() -> dict:
    """For the host's health check and a keep-alive ping (free hosts sleep after 15 idle minutes)."""
    return {"ok": True, "sheets": sheets.book() is not None, "staff_phone": bool(os.environ.get("STAFF_PHONE"))}


def login_required() -> bool:
    """REQUIRE_LOGIN set: calls need an account (username + password). Unset: open page (local dev)."""
    return bool(os.environ.get("REQUIRE_LOGIN"))


def bearer(request: Request) -> str | None:
    """The logged-in username from an `Authorization: Bearer <token>` header, if any."""
    auth = request.headers.get("authorization", "")
    return accounts.user(auth[7:]) if auth.startswith("Bearer ") else None


def _attempt(request: Request, ok: bool) -> bool:
    """Count failed sign-ins per IP per day (max 20) so passwords can't be guessed."""
    key = (quota_day(), client_ip(request))
    if login_failures[key] >= 20:
        return False
    login_failures[key] += not ok
    return ok


@app.get("/mine")
def mine(request: Request) -> dict:
    """The logged-in user's upcoming test rides, callback requests and waitlist entries, for the page."""
    if not (username := bearer(request)):
        return {"error": "தயவுசெய்து உள்நுழையுங்கள்."}
    who = f"user:{username}"
    rides = [{"date": r["date"], "slot": r["slot"], "bike": BIKE_NAMES.get(r["bike_id"], r["bike_id"])}
             for r in rows("SELECT date, slot, bike_id FROM test_rides WHERE phone=? AND date>=? ORDER BY date, slot", who, _today())]
    return {"test_rides": rides,
            "callbacks": rows("SELECT ts, reason, preferred_time FROM callbacks WHERE phone=? ORDER BY id DESC LIMIT 5", who),
            "waitlist": [{"bike": BIKE_NAMES.get(w["bike_id"], w["bike_id"]), "colour": w["colour"]}
                         for w in rows("SELECT bike_id, colour FROM waitlist WHERE phone=? ORDER BY id DESC", who)]}


@app.post("/login")
async def login(request: Request) -> dict:
    """Username + password -> login token, from any device."""
    body = await request.json()
    name, password = str(body.get("username", "")), str(body.get("password", ""))
    if not _attempt(request, accounts.check(name, password)):
        return {"error": "பயனர் பெயர் அல்லது கடவுச்சொல் தவறு."}
    return {"token": accounts.token(name), "username": accounts.clean(name)}


@app.get("/catalog")
def catalog() -> dict:
    """Public showroom card and bike gallery for the page (the same facts Maya tells any caller)."""
    return {"name": SHOWROOM.get("name_tamil", SHOWROOM["name"]), "address": SHOWROOM.get("address_tamil", SHOWROOM["address"]),
            "map": SHOWROOM["address"], "hours": SHOWROOM.get("hours_tamil", SHOWROOM["hours"]),
            "photos": sorted(p.name for p in PHOTOS.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}),
            "bikes": [{"name": f"{b['brand']} {b['model']}", "type": b["type"],
                       "from": on_road(min(v["ex_showroom"] for v in b["variants"])),
                       "colours": [c for c, n in b["stock"].items() if n > 0]} for b in BIKES]}


@app.get("/")
def page() -> FileResponse:
    """The 'Talk to Maya' page: a free voice channel from any browser."""
    return FileResponse(PAGE)


@app.websocket("/talk")
async def talk(ws: WebSocket) -> None:
    """Browser call: binary frames are 16 kHz PCM in / 24 kHz PCM out; text frames are JSON events."""
    await ws.accept()
    visitor, username = ws.query_params.get("id", "")[:40], None
    if login_required():  # the page sends its login token as the first message, never in the URL (URLs get logged)
        try:
            username = accounts.user(str(json.loads(await asyncio.wait_for(ws.receive_text(), 10)).get("token", "")))
        except Exception:
            pass
        if not username:
            await ws.send_json({"type": "busy", "data": "மீண்டும் உள்நுழையுங்கள்."})  # the page matches this text
            await ws.close()
            return
    who = person(visitor, ws, username)
    if busy := admit(who):
        await ws.send_json({"type": "busy", "data": busy})
        await ws.close()
        return
    with metered(who) as limit:
        await _talk(ws, visitor, username, who, limit)


async def _talk(ws: WebSocket, visitor: str, username: str | None, who: str, limit: int) -> None:
    """One browser call with Maya, from greeting to hang-up."""
    await ws.send_json({"type": "limit", "data": limit})
    done = asyncio.Event()

    async def emit(kind: str, data) -> None:
        if kind == "audio":
            await ws.send_bytes(data)
        else:
            await ws.send_json({"type": kind, "data": data})
        if kind == "end":
            done.set()

    try:
        caller = f"user:{username}" if username else f"web:{visitor}" if visitor else "web"  # memory and bookings key
        async with Call(caller, emit, max_seconds=limit, about=limits_note(who)) as call:
            await call.say(HELLO)
            reader = asyncio.create_task(_browser_reader(ws, call))
            await asyncio.wait([reader, asyncio.create_task(done.wait())], return_when=asyncio.FIRST_COMPLETED)
            reader.cancel()
    except WebSocketDisconnect:
        pass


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
    """This website's daily limits, so Maya answers questions about them from facts, not guesses."""
    reset = datetime.combine(quota_day() + timedelta(days=1), time(), RESET_TZ).astimezone(ZoneInfo("Asia/Kolkata"))
    return (f"Website limits: each person gets {PERSON_MINUTES} minutes of talk and {CALLS_PER_DAY} calls a day, and one call lasts "
            f"at most {MAX_CALL_SECONDS // 60} minutes. This caller has {max(0, CALLS_PER_DAY - calls_today[(quota_day(), who)])} "
            f"calls left today after this one. Limits reset daily at {reset:%-I:%M %p} India time."
            + ("" if who.startswith("tel:") else " A timer on the caller's screen counts down this call's time, and the pill at the top shows their minutes left today."))


def client_ip(conn: Request | WebSocket) -> str:
    """The visitor's real IP behind a tunnel or host proxy, so per-visitor limits aren't shared by everyone."""
    h = conn.headers
    return h.get("cf-connecting-ip") or h.get("x-forwarded-for", "").split(",")[0].strip() or (conn.client.host if conn.client else "")


def person(visitor: str, conn: Request | WebSocket, username: str | None = None) -> str:
    """Who is calling, for limits: the account, else the id this browser keeps (family on one WiFi count apart), else the IP."""
    return f"user:{username}" if username else f"id:{visitor}" if visitor else f"ip:{client_ip(conn)}"


def person_seconds_left(who: str) -> int:
    return max(0, int(PERSON_MINUTES * 60 - person_seconds[(quota_day(), who)]))


def quota_day():
    return datetime.now(RESET_TZ).date()


def seconds_left() -> int:
    return max(0, int(DAILY_MINUTES * 60 - seconds_used[quota_day()]))


def admit(who: str) -> str | None:
    """None if this visitor may start a call now, else the reason shown to them."""
    if live_calls >= MAX_CONCURRENT:
        return "மாயா இப்போ வேற அழைப்புகளில் இருக்காங்க. ஒரு நிமிஷம் கழிச்சு முயற்சி பண்ணுங்க."
    if seconds_left() < 30:
        return "இன்றைய மொத்த பேச்சு நேரம் முடிந்துவிட்டது. கீழே காட்டிய நேரத்தில் மீண்டும் கிடைக்கும்."
    key = (quota_day(), who)
    if person_seconds_left(who) < 30:
        return "உங்கள் இன்றைய பேச்சு நேரம் முடிந்துவிட்டது. கீழே காட்டிய நேரத்தில் மீண்டும் கிடைக்கும்."
    if calls_today[key] >= CALLS_PER_DAY:
        return "உங்கள் இன்றைய அழைப்புகள் முடிந்துவிட்டன. கீழே காட்டிய நேரத்துக்குப் பிறகு முயற்சி பண்ணுங்க."
    calls_today[key] += 1
    return None


@app.get("/quota")
def quota(request: Request) -> dict:
    """What the page shows: this person's minutes and calls left, the site's share left, and when all of it resets."""
    reset = datetime.combine(quota_day() + timedelta(days=1), time(), RESET_TZ)
    username = bearer(request)
    who, left = person(request.query_params.get("id", "")[:40], request, username), seconds_left()
    mine = min(person_seconds_left(who), left)  # the site budget can run out before a person's own
    return {"locked": login_required() and not username, "username": username, "percent_left": round(100 * left / (DAILY_MINUTES * 60)), "minutes_left": left // 60,
            "my_minutes_left": mine // 60, "my_minutes_total": PERSON_MINUTES,
            "my_percent_left": round(100 * mine / (PERSON_MINUTES * 60)),
            "calls_left": max(0, CALLS_PER_DAY - calls_today[(quota_day(), who)]),
            "max_call_minutes": MAX_CALL_SECONDS // 60, "resets_at": reset.isoformat()}


async def _browser_reader(ws: WebSocket, call: Call) -> None:
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return
        if msg.get("bytes"):
            await call.audio(msg["bytes"])
        elif msg.get("text") and (typed := json.loads(msg["text"]).get("text")):
            await call.say(typed)  # typed message from the page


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
    """Incoming phone call: stream its audio to our /stream socket, unless today's limits are used up."""
    if admit(f"tel:{params.get('From', '')}"):  # the same limits as the web page; they also cap Twilio spend
        return twiml(f'<Say voice="Google.ta-IN-Standard-A" language="ta-IN">{PHONE_BUSY}</Say><Hangup/>')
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

    caller = start["start"].get("customParameters", {}).get("from", "")
    try:
        with metered(f"tel:{caller}") as limit:
            await _phone(ws, caller, call_sid, limit, emit, ending)
    except WebSocketDisconnect:
        pass


async def _phone(ws: WebSocket, caller: str, call_sid: str, limit: int, emit, ending: dict) -> None:
    """One phone call with Maya; ends when Twilio stops the stream or Maya's goodbye has played."""
    async with Call(caller, emit, max_seconds=limit, about=limits_note(f"tel:{caller}")) as call:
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


@app.post("/leads/users")
async def users(request: Request, _: None = Depends(owner)) -> Response:
    """Add a login or reset its password ("save"), or delete it ("remove"). Owner only."""
    if request.headers.get("origin", "").split("://")[-1] != request.headers["host"]:
        raise HTTPException(403, "cross-site form")  # browsers resend Basic auth cross-site; block forged forms
    form = await request.form()
    username, error = str(form.get("username", "")), None
    if form.get("action") == "remove":
        accounts.remove(username)
    else:
        error = accounts.save(username, str(form.get("password", "")))
    note = f"?error={quote(error)}" if error else f"?ok={quote(accounts.clean(username))}"
    return Response(status_code=303, headers={"Location": f"/leads{note}"})


@app.get("/leads", response_class=HTMLResponse)
def leads(request: Request, _: None = Depends(owner)) -> str:
    """Owner dashboard: logins, test rides, callbacks, waitlist, call summaries."""

    def table(title: str, data: list[dict]) -> str:
        if not data:
            return f"<h2>{title}</h2><p>இன்னும் எதுவும் இல்லை.</p>"
        head = "".join(f"<th>{escape(sheets.HEADERS.get(k, k))}</th>" for k in data[0])
        body = "".join("<tr>" + "".join(f"<td>{escape(str(sheets._out(k, v) or ''))}</td>" for k, v in r.items()) + "</tr>" for r in data)
        return f"<h2>{title}</h2><table><tr>{head}</tr>{body}</table>"

    return (f"<html><head><title>{SHOWROOM['name']} வாடிக்கையாளர்கள்</title><style>body{{font-family:sans-serif;margin:2em}}"
            "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}</style></head><body>"
            f"<html lang=ta><h1>{escape(SHOWROOM.get('name_tamil', SHOWROOM['name']))}</h1>" + _users_section(request)
            + table("டெஸ்ட் ரைடுகள்", rows("SELECT * FROM test_rides ORDER BY date, slot"))
            + table("திரும்ப அழைக்க வேண்டியவர்கள்", rows("SELECT id, ts, name, contact, reason, preferred_time FROM callbacks ORDER BY id DESC"))
            + table("ஸ்டாக் காத்திருப்பு", rows("SELECT id, ts, name, contact, bike_id, colour FROM waitlist ORDER BY id DESC"))
            + table("அழைப்புகள்", rows("SELECT id, ts, phone, name, temperature, interest, budget, summary, follow_up FROM calls ORDER BY id DESC"))
            + "</body></html>")


def _users_section(request: Request) -> str:
    """Who can log in, plus forms to add, reset, and remove logins."""
    q = request.query_params
    note = (f"<p style='color:#c62828'>{escape(q['error'])}</p>" if "error" in q
            else f"<p style='color:#0a7d32'>{escape(q['ok'])} சேமிக்கப்பட்டது.</p>" if "ok" in q else "")
    people = "".join(
        f"<tr><td>{escape(u['username'])}</td><td>{escape(u['ts'] or '')}</td><td><form method=post action=/leads/users "
        f"onsubmit=\"return confirm('{escape(u['username'])} நீக்கவா?')\"><input type=hidden name=action value=remove>"
        f"<input type=hidden name=username value='{escape(u['username'])}'><button>நீக்கு</button></form></td></tr>"
        for u in rows("SELECT username, ts FROM users ORDER BY username"))
    return ("<h2>உள்நுழைவுகள்</h2>" + note
            + "<form method=post action=/leads/users><input name=username placeholder='பயனர் பெயர்' autocapitalize=none required> "
              "<input name=password type=password placeholder='கடவுச்சொல் (6+ எழுத்துகள்)' autocomplete=new-password required> "
              "<button>சேர் / கடவுச்சொல் மாற்று</button></form>"
            + (f"<table><tr><th>பயனர் பெயர்</th><th>உருவாக்கிய நேரம்</th><th></th></tr>{people}</table>" if people else "<p>இன்னும் உள்நுழைவு இல்லை.</p>"))

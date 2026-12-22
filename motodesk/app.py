"""MotoDesk's HTTP surface: the phone line (Twilio Agent Connect) and the owner dashboard.

A caller dials the Twilio number; Twilio posts to /twiml, which connects the call's audio to /ws, where Maya
(one `Call`, Gemini Live) talks with them. Both routes come from Twilio Agent Connect and only accept requests signed
with the account's auth token. Bookings and call summaries show on /leads and in the Google Sheet.
"""

import os
import secrets
from html import escape

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402
from fastapi.security import HTTPBasic, HTTPBasicCredentials  # noqa: E402

from motodesk import sheets, voice  # noqa: E402
from motodesk.store import SHOWROOM, rows  # noqa: E402

app = FastAPI(title="MotoDesk")
phone_line = None  # the TAC VoiceChannel, when Twilio is configured
if voice.configured():
    from tac.server import TACFastAPIServer

    tac, phone_line = voice.build()
    TACFastAPIServer(tac=tac, voice_channel=phone_line, app=app)  # adds the signed /twiml and /ws routes and call events


@app.get("/health")
def health() -> dict:
    """For the host's health check and a keep-alive ping (free hosts sleep after 15 idle minutes)."""
    return {"ok": True, "sheets": sheets.book() is not None, "phone": phone_line is not None,
            "staff_phone": bool(os.environ.get("STAFF_PHONE"))}


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    """What someone opening the server's address sees: the number to call."""
    number = escape(os.environ.get("TWILIO_PHONE_NUMBER", ""))
    return (f"<html lang=ta><head><meta name=viewport content='width=device-width'><title>{escape(SHOWROOM['name'])}</title></head>"
            f"<body style='font-family:sans-serif;margin:2em'><h1>{escape(SHOWROOM.get('name_tamil', SHOWROOM['name']))}</h1>"
            + (f"<p>மாயாவிடம் பேச அழையுங்கள்: <a href='tel:{number}'>{number}</a></p>" if number else "<p>தொலைபேசி எண் விரைவில்.</p>")
            + "</body></html>")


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

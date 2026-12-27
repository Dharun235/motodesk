"""MotoDesk's HTTP surface: the phone line (Twilio Agent Connect), the page to call from a browser, and the admin page.

A caller dials the Twilio number, or presses Call on the home page; Twilio posts to /twiml, which connects the call's
audio to /ws, where Maya (one `Call`, Gemini Live) talks with them. Both routes come from Twilio Agent Connect and only
accept requests signed with the account's auth token. Bookings and call summaries show on /admin and in the Google Sheet.
"""

import json
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, RedirectResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402
from twilio.base.exceptions import TwilioException  # noqa: E402

from motodesk import auth, browser, limits, sheets, tools, voice  # noqa: E402
from motodesk.store import BIKES, SHOWROOM, rows  # noqa: E402

WEB = Path(__file__).parent / "web"
BIKE_NAMES = {b["id"]: f"{b['brand']} {b['model']}" for b in BIKES}

app = FastAPI(title="MotoDesk", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=WEB))
app.include_router(auth.router)
phone_line = None  # the TAC VoiceChannel, when Twilio is configured
if voice.configured():
    from tac.server import TACFastAPIServer
    from tac.server.signature_validation import build_http_signature_dependency

    tac, phone_line = voice.build()
    TACFastAPIServer(tac=tac, voice_channel=phone_line, app=app)  # adds the signed /twiml and /ws routes and call events
    app.include_router(browser.router)

    @app.post("/spend", dependencies=[Depends(build_http_signature_dependency(os.environ["TWILIO_AUTH_TOKEN"]))])
    def spend_alert() -> dict:
        """Twilio's usage trigger: today's spend passed the alert, so take no more calls today and tell the owner."""
        limits.stop_for_today()
        tools.notify_owner("MotoDesk: Twilio spend passed today's alert. Maya takes no more calls until tomorrow.")
        return {"stopped": True}


@app.get("/health")
def health() -> dict:
    """For the host's health check and a keep-alive ping (free hosts sleep after 15 idle minutes)."""
    return {"ok": True, "sheets": sheets.book() is not None, "phone": phone_line is not None,
            "talk": phone_line is not None and auth.enabled("talk"), "staff_phone": bool(os.environ.get("STAFF_PHONE"))}


@app.get("/")
def home() -> FileResponse:
    """The page to call Maya from: her phone number, and a browser call behind TALK_PASSWORD."""
    return FileResponse(WEB / "index.html")


@app.get("/info")
def info(request: Request) -> dict:
    """What the pages need to know before anyone signs in."""
    return {"showroom": SHOWROOM["name"], "city": SHOWROOM["city"], "number": os.environ.get("TWILIO_PHONE_NUMBER", ""),
            "talk": phone_line is not None and auth.enabled("talk"),
            "signed_in": {role: auth.signed_in(request, role) for role in auth.PASSWORDS}}


@app.get("/admin")
def admin() -> FileResponse:
    """The admin page; it holds no data until someone signs in."""
    return FileResponse(WEB / "admin.html")


@app.get("/talk")
@app.get("/leads")
def moved(request: Request) -> RedirectResponse:
    """Earlier addresses people may have saved."""
    return RedirectResponse("/admin" if request.url.path == "/leads" else "/")


@app.get("/admin/data", dependencies=[Depends(auth.require("admin"))])
def admin_data() -> dict:
    """Everything the admin page shows, newest calls first."""
    def named(records: list[dict]) -> list[dict]:
        return [{**r, "bike": BIKE_NAMES.get(r["bike_id"], r["bike_id"])} for r in records]

    def lines(transcript: str | None) -> list:
        try:
            return json.loads(transcript or "[]")
        except ValueError:  # cut short to fit a Google Sheets cell
            return []

    calls = rows("SELECT * FROM calls ORDER BY id DESC LIMIT 200")
    return {"calls": [{**c, "transcript": lines(c["transcript"])} for c in calls],
            "test_rides": named(rows("SELECT * FROM test_rides WHERE date >= date('now') ORDER BY date, slot")),
            "callbacks": rows("SELECT * FROM callbacks ORDER BY id DESC LIMIT 200"),
            "waitlist": named(rows("SELECT * FROM waitlist ORDER BY id DESC LIMIT 200")),
            "minutes_used": round(limits.seconds_used[limits.quota_day()] / 60), "minutes_limit": limits.DAILY_MINUTES}


class Ring(BaseModel):
    to: str = Field(pattern=r"^\+[1-9]\d{7,14}$")


@app.post("/admin/call", dependencies=[Depends(auth.require("admin"))])
async def admin_call(ring: Ring) -> dict:
    """Have Maya phone a customer."""
    if not phone_line:
        raise HTTPException(503)
    try:
        await voice.ring(phone_line, ring.to)
    except TwilioException as e:  # e.g. a trial account may only ring verified numbers
        raise HTTPException(502, getattr(e, "msg", "Twilio refused the call")) from e
    return {"calling": True}

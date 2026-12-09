"""HTTP + WebSocket entry points: Twilio voice webhook, Conversation Relay socket, handoff, leads dashboard."""

import json
import os
import secrets
from html import escape

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import HTMLResponse, Response  # noqa: E402
from fastapi.security import HTTPBasic, HTTPBasicCredentials  # noqa: E402
from twilio.request_validator import RequestValidator  # noqa: E402

from motodesk.agent import Call  # noqa: E402
from motodesk.store import BIKES, SHOWROOM, rows  # noqa: E402

STAFF_PHONE = os.environ.get("STAFF_PHONE", "")

# Voices per language: Twilio's recommended Conversation Relay defaults for Indian languages.
LANGS = {
    "en-IN": ("ElevenLabs", "mCQMfsqGDT6IDkEKR20a", "Deepgram", "nova-3-general"),
    "hi-IN": ("ElevenLabs", "IvLWq57RKibBrqZGpQrC", "Deepgram", "nova-3-general"),
    "ta-IN": ("ElevenLabs", "ZhJ5LanYnCmLKQUXvsV7", "Google", "long"),
}
GREETING = (f"Vanakkam, welcome to {SHOWROOM['name']}! I'm Maya, the showroom's AI assistant. "
            "You can talk to me in English, Tamil, or Hindi. Which bike are you looking for today?")
HINTS = ",".join(sorted({b["brand"] for b in BIKES} | {b["model"] for b in BIKES}))

app = FastAPI(title="MotoDesk")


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
async def voice(request: Request, _: dict = Depends(verify_http)) -> Response:
    """Incoming call: hand the audio to Conversation Relay, which talks to our /ws socket."""
    host = request.headers["host"]  # the tunnel/deployment hostname Twilio dialled, so no URL config is needed
    tts, voice_id, stt, model = LANGS["en-IN"]
    languages = "".join(
        f'<Language code="{c}" ttsProvider="{t}" voice="{v}" transcriptionProvider="{s}" speechModel="{m}"/>'
        for c, (t, v, s, m) in LANGS.items()
    )
    return twiml(
        f'<Connect action="https://{host}/handoff">'
        f'<ConversationRelay url="wss://{host}/ws" welcomeGreeting="{escape(GREETING)}" language="en-IN" '
        f'ttsProvider="{tts}" voice="{voice_id}" transcriptionProvider="{stt}" speechModel="{model}" '
        f'interruptible="any" hints="{escape(HINTS)}">{languages}</ConversationRelay></Connect>'
    )


@app.post("/handoff")
async def handoff(params: dict = Depends(verify_http)) -> Response:
    """Conversation Relay ended: transfer to a salesperson if the agent asked for it, else hang up."""
    data = json.loads(params.get("HandoffData") or "{}")
    if data.get("action") == "transfer" and STAFF_PHONE:
        return twiml(f"<Dial>{escape(STAFF_PHONE)}</Dial>")
    return twiml("<Hangup/>")


@app.websocket("/ws")
async def relay(ws: WebSocket) -> None:
    """Conversation Relay socket: text in (caller speech), text out (agent speech)."""
    if not twilio_signed(f"wss://{ws.headers['host']}/ws", {}, ws.headers.get("x-twilio-signature", "")):
        await ws.close(code=1008)
        return
    await ws.accept()
    call: Call | None = None
    try:
        while True:
            msg = await ws.receive_json()
            if msg["type"] == "setup":
                call = Call(ws.send_json, phone=msg.get("from", ""))
                print(f"[call] {msg['callSid']} from ...{call.phone[-4:]}")
            elif msg["type"] == "prompt" and msg.get("last", True):
                print(f"[caller] {msg['voicePrompt']}")
                call.on_prompt(msg["voicePrompt"])
            elif msg["type"] == "interrupt":
                call.on_interrupt(msg.get("utteranceUntilInterrupt", ""))
            elif msg["type"] == "error":
                print(f"[relay error] {msg.get('description')}")
    except WebSocketDisconnect:
        pass
    finally:
        if call:
            call.cancel()


basic = HTTPBasic()


@app.get("/leads", response_class=HTMLResponse)
def leads(creds: HTTPBasicCredentials = Depends(basic)) -> str:
    """Owner dashboard: leads and test rides captured by the agent. Basic auth with DASHBOARD_PASSWORD."""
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
            "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left}</style></head><body>"
            f"<h1>{escape(SHOWROOM['name'])}</h1>"
            + table("Test rides", rows("SELECT * FROM test_rides ORDER BY date, slot"))
            + table("Leads", rows("SELECT * FROM leads ORDER BY id DESC"))
            + "</body></html>")

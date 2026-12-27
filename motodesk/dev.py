"""Run MotoDesk publicly in one command: cloudflared tunnel -> (Twilio number webhook, if configured) -> uvicorn."""

import os
import re
import subprocess
import threading

import uvicorn
from dotenv import load_dotenv
from twilio.rest import Client

from motodesk.browser import point_app

PORT = 8080


def open_tunnel() -> tuple[subprocess.Popen, str]:
    """Start a cloudflared quick tunnel to PORT and return (process, public hostname)."""
    proc = subprocess.Popen(["cloudflared", "tunnel", "--url", f"http://localhost:{PORT}"],
                            stderr=subprocess.PIPE, text=True)
    for line in proc.stderr:
        if m := re.search(r"https://([\w-]+\.trycloudflare\.com)", line):
            # keep draining cloudflared's log so a full pipe never stalls the tunnel
            threading.Thread(target=lambda: [None for _ in proc.stderr], daemon=True).start()
            return proc, m[1]
    raise RuntimeError("cloudflared exited before printing a tunnel URL")


def point_number(host: str) -> None:
    """Send calls to the Twilio number, and calls from the /talk page, to https://host/twiml (Agent Connect's route)."""
    client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
    number = os.environ["TWILIO_PHONE_NUMBER"]
    matches = client.incoming_phone_numbers.list(phone_number=number)
    if not matches:
        raise SystemExit(f"{number} is not a number on this Twilio account")
    matches[0].update(voice_url=f"https://{host}/twiml", voice_method="POST")
    point_app(client, host)
    print(f"[dev] phone {number} and browser calls -> https://{host}/twiml")


def main() -> None:
    load_dotenv()
    tunnel, host = open_tunnel()
    try:
        os.environ["TWILIO_VOICE_PUBLIC_DOMAIN"] = host  # where Agent Connect points Twilio's audio stream and outbound calls
        print(f"[dev] talk to Maya: https://{host}/   dashboard: https://{host}/leads")
        if os.environ.get("TWILIO_PHONE_NUMBER", "").startswith("+") and len(os.environ["TWILIO_PHONE_NUMBER"]) > 8:
            point_number(host)
        uvicorn.run("motodesk.app:app", port=PORT)
    finally:
        tunnel.terminate()

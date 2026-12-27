"""Twilio number admin from the shell: point the number at the deployment, or have Maya call someone.

    uv run motodesk-phone point            # set the number's voice webhook to https://HOST/twiml
    uv run motodesk-phone alert 2         # stop taking calls for the day once Twilio spend passes $2
    uv run motodesk-phone call +9198...    # Maya rings that phone (free to receive in India)

HOST is TWILIO_VOICE_PUBLIC_DOMAIN, else the Render deployment. Calls go out through Twilio Agent Connect, and the
answered call fetches https://HOST/twiml, so it is limited, greeted and handled like an incoming one.
"""

import argparse
import asyncio
import os

from dotenv import load_dotenv
from twilio.rest import Client

from motodesk import voice
from motodesk.dev import point_number

DEFAULT_HOST = "motodesk-4zgs.onrender.com"


ALERT_NAME = "MotoDesk daily spend"


def set_alert(host: str, dollars: float) -> None:
    """Have Twilio post to https://host/spend when a day's spend passes `dollars` (replaces the previous alert)."""
    client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
    for old in client.usage.triggers.list():
        if old.friendly_name == ALERT_NAME:
            old.delete()
    client.usage.triggers.create(friendly_name=ALERT_NAME, usage_category="totalprice", trigger_by="price", recurring="daily",
                                 trigger_value=str(dollars), callback_url=f"https://{host}/spend", callback_method="POST")
    print(f"calls stop for the day once Twilio spend passes ${dollars:g}")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="motodesk-phone")
    parser.add_argument("--host", default=os.environ.get("TWILIO_VOICE_PUBLIC_DOMAIN") or DEFAULT_HOST)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("point", help="set the number's voice webhook to this host")
    alert = sub.add_parser("alert", help="stop calls for the day once today's Twilio spend passes this many dollars")
    alert.add_argument("dollars", type=float)
    ring = sub.add_parser("call", help="have Maya call a phone number (E.164, e.g. +9198...)")
    ring.add_argument("to")
    args = parser.parse_args()
    if args.cmd == "point":
        point_number(args.host)
    elif args.cmd == "alert":
        set_alert(args.host, args.dollars)
    else:
        os.environ["TWILIO_VOICE_PUBLIC_DOMAIN"] = args.host
        _, channel = voice.build()
        print(f"calling {args.to}: {asyncio.run(voice.ring(channel, args.to))}")


if __name__ == "__main__":
    main()

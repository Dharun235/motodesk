"""Twilio number admin from the shell: point the number at the deployment, or have Maya call someone.

    uv run motodesk-phone point            # set the number's voice webhook to https://HOST/voice
    uv run motodesk-phone call +9198...    # Maya rings that phone (free to receive in India)

HOST is MOTODESK_HOST, else the Render deployment. Uses TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER.
"""

import argparse
import os

from dotenv import load_dotenv
from twilio.rest import Client

from motodesk.dev import point_number

DEFAULT_HOST = "motodesk-4zgs.onrender.com"


def call(to: str, host: str) -> str:
    """Start an outbound call from our number to `to`; Twilio fetches https://host/voice once they answer."""
    client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
    made = client.calls.create(to=to, from_=os.environ["TWILIO_PHONE_NUMBER"], url=f"https://{host}/voice")
    return made.sid


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="motodesk-phone")
    parser.add_argument("--host", default=os.environ.get("MOTODESK_HOST", DEFAULT_HOST))
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("point", help="set the number's voice webhook to this host")
    ring = sub.add_parser("call", help="have Maya call a phone number (E.164, e.g. +9198...)")
    ring.add_argument("to")
    args = parser.parse_args()
    if args.cmd == "point":
        point_number(args.host)
    else:
        print(f"calling {args.to}: {call(args.to, args.host)}")


if __name__ == "__main__":
    main()

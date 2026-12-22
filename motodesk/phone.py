"""Twilio number admin from the shell: point the number at the deployment, or have Maya call someone.

    uv run motodesk-phone point            # set the number's voice webhook to https://HOST/twiml
    uv run motodesk-phone call +9198...    # Maya rings that phone (free to receive in India)

HOST is TWILIO_VOICE_PUBLIC_DOMAIN, else the Render deployment. Calls go out through Twilio Agent Connect, and the
answered call fetches https://HOST/twiml, so it is limited, greeted and handled like an incoming one.
"""

import argparse
import asyncio
import os

from dotenv import load_dotenv

from motodesk import voice
from motodesk.dev import point_number

DEFAULT_HOST = "motodesk-4zgs.onrender.com"


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="motodesk-phone")
    parser.add_argument("--host", default=os.environ.get("TWILIO_VOICE_PUBLIC_DOMAIN") or DEFAULT_HOST)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("point", help="set the number's voice webhook to this host")
    ring = sub.add_parser("call", help="have Maya call a phone number (E.164, e.g. +9198...)")
    ring.add_argument("to")
    args = parser.parse_args()
    if args.cmd == "point":
        point_number(args.host)
    else:
        os.environ["TWILIO_VOICE_PUBLIC_DOMAIN"] = args.host
        _, channel = voice.build()
        print(f"calling {args.to}: {asyncio.run(voice.ring(channel, args.to))}")


if __name__ == "__main__":
    main()

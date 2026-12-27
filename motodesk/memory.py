"""Caller memory: after each call, Gemini turns the transcript into a short record that the next call starts with."""

import json
import os
import time

from google.genai import types

from motodesk import tools
from motodesk.store import insert

MODEL = os.environ.get("MODEL", "gemini-3.5-flash-lite")
SCHEMA = {
    "type": "object",
    "properties": {
        "language": {"type": "string", "description": "Language the caller spoke most, named in English, e.g. Tamil"},
        "name": {"type": "string", "description": "Caller's name if they said it, else empty"},
        "interest": {"type": "string", "description": "Bikes or services discussed"},
        "budget": {"type": "string"},
        "temperature": {"type": "string", "enum": ["hot", "warm", "cold"],
                        "description": "hot = booked a ride or wants to buy soon; cold = just asking or not a buyer"},
        "summary": {"type": "string", "description": "Two sentences: what they wanted and what was agreed"},
        "follow_up": {"type": "string", "description": "What staff should do next, or empty"},
    },
    "required": ["language", "name", "interest", "budget", "temperature", "summary", "follow_up"],
}


def summarise(transcript: list[tuple[str, str]]) -> dict:
    """Structured summary of one call for the sales team and the caller's next call."""
    from motodesk.agent import STAFF_LANGUAGE, client  # late import: agent imports this module

    text = "\n".join(f"{who}: {line.strip()}" for who, line in transcript)
    r = client().models.generate_content(
        model=MODEL, contents=f"Summarise this two-wheeler showroom phone call for the sales team. Write every text field in simple {STAFF_LANGUAGE}, whatever language the call was in; keep bike model names as they are.\n\n{text}",
        config=types.GenerateContentConfig(response_mime_type="application/json", response_json_schema=SCHEMA))
    return json.loads(r.text)


def remember(phone: str, transcript: list[tuple[str, str]]) -> dict | None:
    """Store the call's summary and transcript; alert the owner about hot leads. Skips calls where the caller said nothing."""
    if not any(who == "caller" for who, _ in transcript):
        return None
    record = {"summary": "(summary failed)", "temperature": "warm"}  # the transcript is kept either way
    for attempt in range(3):  # free-tier rate limits are brief; this runs after the call, so waiting is fine
        try:
            record = summarise(transcript)
            break
        except Exception as e:
            print(f"[memory] summary attempt {attempt + 1} failed: {e!r}")
            time.sleep(5 * (attempt + 1))
    insert("calls", phone=phone, transcript=json.dumps(transcript, ensure_ascii=False), **record)
    if record.get("temperature") == "hot":
        tools.notify_owner(f"Hot lead {record.get('name') or 'caller'} ({phone[-4:]}): {record.get('interest')}. {record.get('follow_up')}")
    return record

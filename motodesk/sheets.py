"""Google Sheets mirror of the SQLite tables: data survives free-host restarts, and the owner reads it in the Sheets app.

SQLite stays the working store (fast queries, unique slots). Each table is a tab; after every write the tab is
rewritten, and at startup the tabs are loaded back into SQLite. Off unless GOOGLE_SERVICE_ACCOUNT_JSON and SHEET_ID are set.
"""

import json
import os
import re
import threading
from functools import cache

CELL_LIMIT = 45000  # Sheets caps a cell at 50,000 characters; long transcripts are cut
_lock = threading.Lock()  # gspread clients aren't thread-safe, and tools write from worker threads


def sheet_id(value: str) -> str:
    """The id from either a bare id or a full spreadsheet link (people paste the link)."""
    m = re.search(r"/d/([\w-]+)", value)
    return m[1] if m else value.strip()


@cache
def book():
    """The spreadsheet, or None when Sheets isn't configured or can't be opened (the app then runs on SQLite only)."""
    raw, sid = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"), os.environ.get("SHEET_ID")
    if not (raw and sid):
        return None
    import gspread
    try:
        account = json.loads(raw)
        return gspread.service_account_from_dict(account).open_by_key(sheet_id(sid))
    except Exception as e:  # a bad id or missing share must not take the whole site down
        hint = f"share the sheet with {account.get('client_email')} as Editor" if "account" in locals() else "check the key JSON"
        print(f"[sheets] DISABLED, data will not persist: {type(e).__name__}. Check SHEET_ID and {hint}.")
        return None


# The owner reads the sheet in Tamil: tab names, headers and coded values are translated on the way out and back.
TABS = {"calls": "அழைப்புகள்", "test_rides": "டெஸ்ட் ரைடுகள்", "callbacks": "திரும்ப அழைக்க",
        "waitlist": "ஸ்டாக் காத்திருப்பு", "users": "பயனர்கள்"}
HEADERS = {"id": "எண்", "ts": "பதிவு நேரம்", "phone": "அழைத்தவர்", "name": "பெயர்", "interest": "ஆர்வம்",
           "budget": "பட்ஜெட்", "temperature": "வாங்கும் வாய்ப்பு", "summary": "சுருக்கம்",
           "follow_up": "அடுத்து செய்ய வேண்டியது", "transcript": "முழு உரையாடல்", "bike_id": "பைக்", "date": "தேதி",
           "slot": "ரைடு நேரம்", "contact": "தொடர்பு எண்", "reason": "காரணம்", "preferred_time": "விரும்பும் நேரம்",
           "colour": "நிறம்", "username": "பயனர் பெயர்", "salt": "salt (மாற்ற வேண்டாம்)", "pw_hash": "கடவுச்சொல் குறியீடு (மாற்ற வேண்டாம்)"}
LEVELS = {"hot": "அதிகம்", "warm": "நடுத்தரம்", "cold": "குறைவு"}
CALLERS = {"user:": "பயனர்:", "web:": "இணையம்:"}
_back = {v: k for k, v in HEADERS.items()}


def _out(column: str, value):
    """A stored value as the owner should read it."""
    if column == "temperature":
        return LEVELS.get(value, value)
    if column == "phone" and isinstance(value, str):
        return next((t + value[len(e):] for e, t in CALLERS.items() if value.startswith(e)), value)
    return value


def _in(column: str, value):
    """Undo _out when restoring (old English sheets pass through unchanged)."""
    if column == "temperature":
        return {v: k for k, v in LEVELS.items()}.get(value, value)
    if column == "phone":
        return next((e + value[len(t):] for e, t in CALLERS.items() if value.startswith(t)), value)
    return value


def _tab(table: str):
    import gspread
    try:
        return book().worksheet(TABS.get(table, table))
    except gspread.WorksheetNotFound:
        return book().add_worksheet(TABS.get(table, table), rows=100, cols=12)


def load(table: str) -> list[dict]:
    """All rows of a table's tab as dicts with database column names. Falls back to the old English-named tab."""
    import gspread
    with _lock:
        for title in (TABS.get(table, table), table):
            try:
                records = book().worksheet(title).get_all_records(numericise_ignore=["all"])  # keep phones, hashes as text
            except gspread.WorksheetNotFound:
                continue
            return [{_back.get(k, k): _in(_back.get(k, k), v) for k, v in r.items()} for r in records]
        return []


def save(table: str, columns: list[str], data: list[tuple]) -> None:
    """Replace a tab with the table's current rows. Failures are logged, never raised: a call must not die on a sync."""
    values = [[HEADERS.get(c, c) for c in columns]] + [
        ["" if v is None else str(v)[:CELL_LIMIT] if isinstance(v, str) else v for v in (_out(c, v) for c, v in zip(columns, r, strict=True))]
        for r in data]
    try:
        with _lock:
            tab = _tab(table)
            tab.clear()
            tab.update(values, value_input_option="RAW")
    except Exception as e:
        print(f"[sheets] saving {table} failed: {e!r}")

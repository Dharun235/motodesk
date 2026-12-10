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


def _tab(name: str):
    import gspread
    try:
        return book().worksheet(name)
    except gspread.WorksheetNotFound:
        return book().add_worksheet(name, rows=100, cols=12)


def load(table: str) -> list[dict]:
    """All rows of a tab as dicts (empty if the tab is new)."""
    with _lock:
        return _tab(table).get_all_records(numericise_ignore=["all"])  # keep hashes and phone numbers as text


def save(table: str, columns: list[str], data: list[tuple]) -> None:
    """Replace a tab with the table's current rows. Failures are logged, never raised: a call must not die on a sync."""
    values = [columns] + [["" if v is None else str(v)[:CELL_LIMIT] if isinstance(v, str) else v for v in r] for r in data]
    try:
        with _lock:
            tab = _tab(table)
            tab.clear()
            tab.update(values, value_input_option="RAW")
    except Exception as e:
        print(f"[sheets] saving {table} failed: {e!r}")

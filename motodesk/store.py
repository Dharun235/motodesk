"""Showroom data (read-only JSON) and call records (SQLite: call summaries, test rides, callbacks, waitlist),
mirrored to Google Sheets when configured."""

import json
import os
import re
import sqlite3
from pathlib import Path

from motodesk import sheets

DATA = json.loads((Path(__file__).parent.parent / "data" / "showroom.json").read_text())
SHOWROOM, BIKES = DATA["showroom"], DATA["bikes"]

DB = sqlite3.connect(os.environ.get("MOTODESK_DB", "motodesk.db"), check_same_thread=False)
DB.row_factory = sqlite3.Row
DB.executescript("""
CREATE TABLE IF NOT EXISTS calls (
  id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP, phone TEXT, name TEXT, interest TEXT,
  budget TEXT, temperature TEXT, summary TEXT, follow_up TEXT, transcript TEXT);
CREATE TABLE IF NOT EXISTS test_rides (
  id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP, phone TEXT, name TEXT,
  bike_id TEXT, date TEXT, slot TEXT, UNIQUE(bike_id, date, slot));
CREATE TABLE IF NOT EXISTS callbacks (
  id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP, phone TEXT, name TEXT, contact TEXT,
  reason TEXT, preferred_time TEXT);
CREATE TABLE IF NOT EXISTS waitlist (
  id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP, phone TEXT, name TEXT, contact TEXT,
  bike_id TEXT, colour TEXT);
""")
if "language" not in {c["name"] for c in DB.execute("PRAGMA table_info(calls)")}:  # databases from before Maya was multilingual
    DB.execute("ALTER TABLE calls ADD COLUMN language TEXT")
TABLES = ["calls", "test_rides", "callbacks", "waitlist"]


def sync(table: str) -> None:
    """Push one table to its Sheets tab (no-op without Sheets)."""
    if sheets.book():
        cur = DB.execute(f"SELECT * FROM {table} ORDER BY id")
        sheets.save(table, [c[0] for c in cur.description], [tuple(r) for r in cur])


def restore() -> None:
    """Make SQLite match the spreadsheet: on a free host the local file is gone after every restart."""
    for table in TABLES:
        data = sheets.load(table)
        DB.execute(f"DELETE FROM {table}")
        for row in data:
            DB.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        DB.commit()
        print(f"[sheets] restored {len(data)} {table}")


if sheets.book():
    restore()


def find_bike(query: str) -> dict | None:
    """Return the bike whose id, model, or 'brand model' best matches a spoken query."""
    q = query.lower().replace("-", " ")
    for b in BIKES:
        names = {b["id"].replace("-", " "), b["model"].lower(), f"{b['brand']} {b['model']}".lower()}
        if q in names:
            return b
    hits = [b for b in BIKES if q in f"{b['brand']} {b['model']}".lower() or b["model"].lower() in q]
    return hits[0] if hits else None


def insert(table: str, **row) -> int:
    """Insert a row into `table` and return its id. Raises sqlite3.IntegrityError on conflicts."""
    cols = ", ".join(row)
    cur = DB.execute(f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    DB.commit()
    sync(table)
    return cur.lastrowid


def execute(sql: str, *args) -> int:
    """Run an UPDATE/DELETE and return how many rows it touched. Raises sqlite3.IntegrityError on conflicts."""
    n = DB.execute(sql, args).rowcount
    DB.commit()
    if n:
        sync(re.search(r"(?:UPDATE|FROM)\s+(\w+)", sql, re.I)[1])
    return n


def rows(sql: str, *args) -> list[dict]:
    """Run a SELECT and return rows as dicts."""
    return [dict(r) for r in DB.execute(sql, args)]


def caller_history(phone: str) -> list[dict]:
    """What we remember about a caller: recent call summaries and test rides, newest first."""
    calls = rows("SELECT ts, language, name, interest, summary, follow_up FROM calls WHERE phone=? ORDER BY id DESC LIMIT 3", phone)
    rides = rows("SELECT ts, bike_id, date, slot FROM test_rides WHERE phone=? ORDER BY id DESC LIMIT 3", phone)
    return [{"call": r} for r in calls] + [{"test_ride": r} for r in rides]

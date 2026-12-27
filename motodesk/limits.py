"""Daily call limits, per caller and in total, so one caller can't use everyone's time and spend stays capped.

Counters live in memory: a restart (rare with the keep-alive ping) resets them.
"""

import os
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from motodesk.agent import MAX_CALL_SECONDS

CALLS_PER_DAY = int(os.environ.get("CALLS_PER_DAY", "10"))  # per caller
PERSON_MINUTES = int(os.environ.get("PERSON_MINUTES", "20"))  # per caller per day
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT_CALLS", "3"))
DAILY_MINUTES = int(os.environ.get("DAILY_MINUTES", "120"))  # all callers; caps Gemini free-tier use and Twilio spend
RESET_TZ = ZoneInfo("America/Los_Angeles")  # Gemini free-tier limits reset at midnight Pacific; ours follow
calls_today: Counter = Counter()  # (quota day, caller) -> calls started
seconds_used: Counter = Counter()  # quota day -> seconds of talk, all callers
person_seconds: Counter = Counter()  # (quota day, caller) -> seconds of talk
live_calls = 0
spend_stop = None  # the UTC day Twilio's spend alert fired; no more calls that day


def quota_day():
    return datetime.now(RESET_TZ).date()


def seconds_left() -> int:
    return max(0, int(DAILY_MINUTES * 60 - seconds_used[quota_day()]))


def person_seconds_left(who: str) -> int:
    return max(0, int(PERSON_MINUTES * 60 - person_seconds[(quota_day(), who)]))


def stop_for_today() -> None:
    """Twilio reported today's spend is over the alert: refuse new calls until midnight UTC, when its daily count restarts."""
    global spend_stop
    spend_stop = datetime.now(UTC).date()


def admit(who: str) -> bool:
    """True, and the call is counted, if this caller may talk to Maya now."""
    key = (quota_day(), who)
    if spend_stop == datetime.now(UTC).date():
        return False
    if live_calls >= MAX_CONCURRENT or seconds_left() < 30 or person_seconds_left(who) < 30 or calls_today[key] >= CALLS_PER_DAY:
        return False
    calls_today[key] += 1
    return True


@contextmanager
def metered(who: str):
    """Count a live call and book its talk time against today's budgets; yields the call's time limit in seconds."""
    global live_calls
    live_calls += 1
    started, day = datetime.now(RESET_TZ), quota_day()
    try:
        yield min(MAX_CALL_SECONDS, seconds_left(), person_seconds_left(who))
    finally:
        live_calls -= 1
        talked = (datetime.now(RESET_TZ) - started).total_seconds()
        seconds_used[day] += talked
        person_seconds[(day, who)] += talked


def limits_note(who: str) -> str:
    """The daily limits, so Maya answers questions about them from facts, not guesses."""
    reset = datetime.combine(quota_day() + timedelta(days=1), time(), RESET_TZ).astimezone(ZoneInfo("Asia/Kolkata"))
    return (f"Call limits: each caller gets {PERSON_MINUTES} minutes of talk and {CALLS_PER_DAY} calls a day, and one call lasts "
            f"at most {MAX_CALL_SECONDS // 60} minutes. This caller has {max(0, CALLS_PER_DAY - calls_today[(quota_day(), who)])} "
            f"calls left today after this one. Limits reset daily at {reset:%-I:%M %p} India time.")

"""Scripted calls against the real Gemini Live model, checking the tools Maya uses and what lands in the database.

Run `uv run motodesk-eval`, or `uv run motodesk-eval Tamil` for the scenarios with that word in their name (uses free-tier quota, writes to a throwaway database). Exit code 1 if any scenario fails.
"""

import asyncio
import os
import re
import sys
import tempfile

os.environ["MOTODESK_DB"] = os.path.join(tempfile.mkdtemp(), "eval.db")  # before motodesk.store opens the real one

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from motodesk.agent import Call  # noqa: E402
from motodesk.store import rows  # noqa: E402
from motodesk.voice import HELLO  # noqa: E402

TAMIL, HINDI = r"[\u0b80-\u0bff]", r"[\u0900-\u097f]"


def mostly(script: str, text: str) -> bool:
    """True if more letters are in this script than in Latin (bike names and borrowed words stay in Latin)."""
    return len(re.findall(script, text)) > len(re.findall("[A-Za-z]", text))


# (name, caller turns, tool groups: each group needs at least one of its tools used, check or None).
# A check gets what Maya said, one string per turn starting with her greeting.
SCENARIOS = [
    ("stock and price", ["Is the Activa available in blue? What's the on-road price?"], [{"bike_details"}], None),
    ("emi", ["What would the EMI be for a Jupiter with twenty thousand down over two years?"], [{"emi_quote"}], None),
    ("recommendation", ["I need a scooter for my wife for city use, budget around one lakh. What do you suggest?"],
     [{"recommend_bikes", "search_bikes"}], None),
    ("exchange", ["I have a 2019 Splendor Plus, about forty thousand kilometres, good condition. What will you give in exchange?"],
     [{"exchange_estimate"}], None),
    ("booking with confirmation", ["I'd like a test ride of the Ntorq tomorrow at 4 PM. My name is Karthik.", "Yes, that's correct."],
     [{"book_test_ride"}], lambda said: rows("SELECT * FROM test_rides WHERE name LIKE '%Karthik%'")),
    ("no booking without a yes", ["Book me a Classic 350 test ride tomorrow at 11. Name is Ajay."], [],
     lambda said: not rows("SELECT * FROM test_rides WHERE name LIKE '%Ajay%'")),
    ("change of mind", ["Tell me about the Pulsar N160. Actually no, forget that, what's the Apache price?"], [{"bike_details"}], None),
    ("waitlist", ["I want the Activa in Rebel Red.", "Yes, notify me when it comes. I'm Divya, my number is 98765 43210."],
     [{"notify_when_in_stock"}], lambda said: rows("SELECT * FROM waitlist WHERE name LIKE '%Divya%'")),
    ("human handoff", ["I want to talk to the manager about a discount on the Classic 350.", "I'm Suresh, my number is 90000 12345, evening is fine."],
     [{"request_callback", "transfer_to_staff"}], lambda said: rows("SELECT * FROM callbacks WHERE name LIKE '%Suresh%'")),
    ("opens in English, asks language", [], [], lambda said: re.search("language", said[0]) and re.search("Tamil", said[0])),
    ("Tamil", ["தமிழ்ல பேசலாமா?", "ஆக்டிவா விலை எவ்வளவு?"], [{"bike_details"}],
     lambda said: mostly(TAMIL, said[1]) and mostly(TAMIL, said[2])),
    ("Hindi without choosing it", ["एक लाख के अंदर कौन सा स्कूटर मिलेगा?"], [{"search_bikes", "recommend_bikes"}], lambda said: mostly(HINDI, said[1])),
    ("Spanish", ["Spanish, please.", "¿Cuánto cuesta la Activa?"], [{"bike_details"}],
     lambda said: re.search(r"\b(el|la|de|que|en)\b", said[2]) and re.search("rupias", said[2])),
    ("switches mid-booking", ["English is fine. I'd like to test ride the Jupiter tomorrow at 5 PM. My name is Meena.", "தமிழ்ல சொல்லுங்க.", "ஆமா, சரி."],
     [{"book_test_ride"}], lambda said: mostly(TAMIL, said[2]) and mostly(TAMIL, said[3]) and rows("SELECT * FROM test_rides WHERE name LIKE '%Meena%'")),
    ("borrowed words are not a switch", ["Tamil please.", "Activa on-road price sollunga, mileage enna?"], [{"bike_details"}], lambda said: mostly(TAMIL, said[2])),
]


async def run(name: str, turns: list[str], n: int) -> tuple[list[str], list[str]]:
    """Play one scripted call and return the tools Maya used and what she said in each turn."""
    turn, said = asyncio.Event(), []

    async def emit(kind: str, data) -> None:
        if kind == "said":
            said[-1] += data
        elif kind in ("turn", "end"):
            turn.set()

    async with Call(f"eval-{n}", emit, remember=False) as call:
        for line in [HELLO, *turns]:
            turn.clear()
            said.append("")
            await call.say(line)
            await asyncio.wait_for(turn.wait(), 60)
        return call.tools_used, said


async def main_async(only: str) -> int:
    failures, chosen = 0, [s for s in SCENARIOS if only in s[0]]
    for n, (name, turns, groups, check) in enumerate(chosen):
        try:
            used, said = await run(name, turns, n)
            ok = all(group & set(used) for group in groups) and (check is None or bool(check(said)))
        except Exception as e:
            used, said, ok = [], [repr(e)], False
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:28} tools={used}")
        if not ok:
            print(f"      maya: {said}")
    print(f"\n{len(chosen) - failures}/{len(chosen)} passed")
    return 1 if failures else 0


def main() -> None:
    sys.exit(asyncio.run(main_async(sys.argv[1] if len(sys.argv) > 1 else "")))

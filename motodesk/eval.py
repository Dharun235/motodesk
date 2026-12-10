"""Scripted calls against the real Gemini Live model, checking the tools Maya uses and what lands in the database.

Run `uv run motodesk-eval` (uses free-tier quota, writes to a throwaway database). Exit code 1 if any scenario fails.
"""

import asyncio
import os
import sys
import tempfile

os.environ["MOTODESK_DB"] = os.path.join(tempfile.mkdtemp(), "eval.db")  # before motodesk.store opens the real one

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from motodesk.agent import Call  # noqa: E402
from motodesk.store import rows  # noqa: E402

# (name, caller turns, tool groups: each group needs at least one of its tools used, check on the database or None)
SCENARIOS = [
    ("stock and price", ["Is the Activa available in blue? What's the on-road price?"], [{"bike_details"}], None),
    ("emi", ["What would the EMI be for a Jupiter with twenty thousand down over two years?"], [{"emi_quote"}], None),
    ("recommendation", ["I need a scooter for my wife for city use, budget around one lakh. What do you suggest?"],
     [{"recommend_bikes", "search_bikes"}], None),
    ("exchange", ["I have a 2019 Splendor Plus, about forty thousand kilometres, good condition. What will you give in exchange?"],
     [{"exchange_estimate"}], None),
    ("booking with confirmation", ["I'd like a test ride of the Ntorq tomorrow at 4 PM. My name is Karthik.", "Yes, that's correct."],
     [{"book_test_ride"}], lambda: rows("SELECT * FROM test_rides WHERE name LIKE '%Karthik%'")),
    ("no booking without a yes", ["Book me a Classic 350 test ride tomorrow at 11. Name is Ajay."], [],
     lambda: not rows("SELECT * FROM test_rides WHERE name LIKE '%Ajay%'")),
    ("change of mind", ["Tell me about the Pulsar N160. Actually no, forget that, what's the Apache price?"], [{"bike_details"}], None),
    ("waitlist", ["I want the Activa in Rebel Red.", "Yes, notify me when it comes. I'm Divya, my number is 98765 43210."],
     [{"notify_when_in_stock"}], lambda: rows("SELECT * FROM waitlist WHERE name LIKE '%Divya%'")),
    ("human handoff", ["I want to talk to the manager about a discount on the Classic 350.", "I'm Suresh, my number is 90000 12345, evening is fine."],
     [{"request_callback", "transfer_to_staff"}], lambda: rows("SELECT * FROM callbacks WHERE name LIKE '%Suresh%'")),
]


async def run(name: str, turns: list[str], n: int) -> tuple[list[str], str]:
    """Play one scripted call and return the tools Maya used and the transcript of what she said."""
    turn, said = asyncio.Event(), []

    async def emit(kind: str, data) -> None:
        if kind == "said":
            said.append(data)
        elif kind in ("turn", "end"):
            turn.set()

    async with Call(f"web:eval-{n}", emit, remember=False) as call:
        for line in ["[The call just connected. Greet the caller in one sentence.]", *turns]:
            turn.clear()
            await call.say(line)
            await asyncio.wait_for(turn.wait(), 60)
            said.append(" | ")
        return call.tools_used, "".join(said)


async def main_async() -> int:
    failures = 0
    for n, (name, turns, groups, check) in enumerate(SCENARIOS):
        try:
            used, said = await run(name, turns, n)
            ok = all(group & set(used) for group in groups) and (check is None or bool(check()))
        except Exception as e:
            used, said, ok = [], repr(e), False
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:28} tools={used}")
        if not ok:
            print(f"      maya: {said[:400]}")
    print(f"\n{len(SCENARIOS) - failures}/{len(SCENARIOS)} passed")
    return 1 if failures else 0


def main() -> None:
    sys.exit(asyncio.run(main_async()))

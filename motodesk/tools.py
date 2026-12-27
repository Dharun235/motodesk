"""Tools the voice agent can call: inventory, advice, finance, exchange, test rides, callbacks, waitlist, SMS, call control."""

import asyncio
import json
import os
import sqlite3
from datetime import date

from motodesk.store import BIKES, SHOWROOM, caller_history, execute, find_bike, insert, rows

CALL_CONTROL = {"transfer_to_staff", "end_call", "call_time_left"}  # handled by the call itself, not here
USES = {  # caller's need -> bike types that fit, best first
    "daily city commute": ["scooter", "commuter", "electric scooter"],
    "family or shared use": ["scooter", "electric scooter"],
    "first bike or learner": ["scooter", "commuter", "moped"],
    "highway or long rides": ["cruiser", "sports", "commuter"],
    "style or performance": ["sports", "cruiser"],
    "delivery or heavy daily use": ["commuter", "scooter", "moped"],
}
CONDITION = {"excellent": 1.0, "good": 0.92, "average": 0.82, "poor": 0.68}


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


CONFIRMED = {"type": "boolean", "description": "True only after you read the details back and the caller said yes"}
CONTACT = {"type": "string", "description": "A number to reach the caller on. Leave empty to use the number they are calling from; fill it only if they give another one or their number is hidden."}
SCHEMAS = [
    {"name": "search_bikes", "description": "Find bikes in the showroom by brand, type, or on-road budget. Use for open questions like 'scooters under 1 lakh'.",
     "parameters": _obj({
         "brand": {"type": "string", "description": "e.g. Honda, TVS, Royal Enfield"},
         "type": {"type": "string", "enum": ["scooter", "commuter", "sports", "cruiser", "electric scooter"]},
         "max_on_road_price": {"type": "integer", "description": "Budget in rupees, on-road"},
         "in_stock_only": {"type": "boolean"}}, [])},
    {"name": "recommend_bikes", "description": "Suggest up to three bikes for the caller's need and budget, with reasons. Use when they are unsure what to buy.",
     "parameters": _obj({
         "use": {"type": "string", "enum": list(USES)},
         "max_on_road_price": {"type": "integer", "description": "Budget in rupees, on-road; 0 if not given"},
         "prefer_electric": {"type": "boolean"}}, ["use"])},
    {"name": "bike_details", "description": "Variants, on-road prices, colours in stock, mileage or range for one bike.",
     "parameters": _obj({"bike": {"type": "string", "description": "Model name as the caller said it"}}, ["bike"])},
    {"name": "emi_quote", "description": "Monthly EMI for a bike variant given down payment and tenure.",
     "parameters": _obj({
         "bike": {"type": "string"}, "variant": {"type": "string"},
         "down_payment": {"type": "integer", "description": "Rupees"},
         "months": {"type": "integer", "enum": [12, 18, 24, 36]}}, ["bike", "down_payment", "months"])},
    {"name": "exchange_estimate", "description": "Rough exchange value range for the caller's old two-wheeler. Ask model, year, kilometres and condition first.",
     "parameters": _obj({
         "old_bike": {"type": "string", "description": "Brand and model, e.g. Honda Activa 5G"},
         "year": {"type": "integer", "description": "Year of purchase"},
         "km": {"type": "integer", "description": "Odometer reading"},
         "condition": {"type": "string", "enum": list(CONDITION)},
         "price_when_new": {"type": "integer", "description": "Approximate on-road price when new, if the model is not one we sell; else 0"}},
        ["old_bike", "year", "km", "condition"])},
    {"name": "book_test_ride", "description": "Book a test ride slot.",
     "parameters": _obj({
         "name": {"type": "string"}, "bike": {"type": "string"},
         "date": {"type": "string", "description": "YYYY-MM-DD"},
         "slot": {"type": "string", "enum": SHOWROOM["test_ride_slots"]},
         "caller_confirmed": CONFIRMED}, ["name", "bike", "date", "slot", "caller_confirmed"])},
    {"name": "my_test_rides", "description": "This caller's upcoming test rides (to check, change, or cancel one).",
     "parameters": _obj({}, [])},
    {"name": "change_test_ride", "description": "Move one of this caller's test rides to a new date and slot.",
     "parameters": _obj({
         "booking_id": {"type": "integer"}, "date": {"type": "string", "description": "YYYY-MM-DD"},
         "slot": {"type": "string", "enum": SHOWROOM["test_ride_slots"]},
         "caller_confirmed": CONFIRMED}, ["booking_id", "date", "slot", "caller_confirmed"])},
    {"name": "cancel_test_ride", "description": "Cancel one of this caller's test rides.",
     "parameters": _obj({"booking_id": {"type": "integer"}, "caller_confirmed": CONFIRMED}, ["booking_id", "caller_confirmed"])},
    {"name": "notify_when_in_stock", "description": "Put the caller on the waitlist for a bike or colour that is out of stock; staff call when it arrives.",
     "parameters": _obj({
         "bike": {"type": "string"}, "colour": {"type": "string", "description": "Empty for any colour"},
         "name": {"type": "string"}, "contact": CONTACT}, ["bike", "name"])},
    {"name": "request_callback", "description": "Ask a salesperson to call the caller back: price negotiation, service, complaints, or any question you cannot answer.",
     "parameters": _obj({
         "name": {"type": "string"}, "reason": {"type": "string"}, "contact": CONTACT,
         "preferred_time": {"type": "string", "description": "e.g. today evening, tomorrow 11 AM"}}, ["name", "reason"])},
    {"name": "send_sms", "description": "Text the caller a short summary (bike, price, booking, address). Offer it; send only if they agree.",
     "parameters": _obj({"text": {"type": "string", "description": "Under 300 characters, plain text"}}, ["text"])},
    {"name": "transfer_to_staff", "description": "Put the caller through to a salesperson now. If it fails, use request_callback.",
     "parameters": _obj({"reason": {"type": "string"}}, ["reason"])},
    {"name": "end_call", "description": "Hang up after saying goodbye, when the caller is done.",
     "parameters": _obj({}, [])},
    {"name": "call_time_left", "description": "How many minutes and seconds are left before this call ends automatically. Use when the caller asks how long they can talk.",
     "parameters": _obj({}, [])},
]


def on_road(ex_showroom: int) -> int:
    """Approximate on-road price: ex-showroom plus RTO and insurance."""
    return int(round(ex_showroom * (1 + SHOWROOM["rto_insurance_pct"] / 100), -2))


def emi(principal: float, months: int, rate_pct: float) -> int:
    """Standard reducing-balance EMI."""
    r = rate_pct / 1200
    return round(principal * r * (1 + r) ** months / ((1 + r) ** months - 1))


def _from_price(b: dict) -> int:
    return on_road(min(v["ex_showroom"] for v in b["variants"]))


def _name(b: dict) -> str:
    return f"{b['brand']} {b['model']}"


def search_bikes(brand: str = "", type: str = "", max_on_road_price: int = 0, in_stock_only: bool = True) -> list[dict]:
    """Bikes matching all given filters, cheapest first."""
    out = []
    for b in BIKES:
        price = _from_price(b)
        if brand and brand.lower() not in b["brand"].lower():
            continue
        if type and type != b["type"]:
            continue
        if max_on_road_price and price > max_on_road_price:
            continue
        if in_stock_only and not any(b["stock"].values()):
            continue
        out.append({"bike": _name(b), "type": b["type"], "on_road_from": price})
    return sorted(out, key=lambda x: x["on_road_from"])


def recommend_bikes(use: str, max_on_road_price: int = 0, prefer_electric: bool = False) -> dict:
    """Top three in-stock bikes for a need: type fit first, then running cost, within budget (10% stretch allowed)."""
    types = USES[use]
    picks = []
    for b in BIKES:
        price = _from_price(b)
        if b["type"] not in types or not any(b["stock"].values()):
            continue
        if max_on_road_price and price > max_on_road_price * 1.1:
            continue
        electric = b["type"] == "electric scooter"
        rank = (prefer_electric != electric, types.index(b["type"]), -(b.get("mileage_kmpl") or b.get("range_km") or 0), price)
        why = f"{b.get('mileage_kmpl')} km per litre" if b.get("mileage_kmpl") else f"{b.get('range_km')} km claimed range"
        if b["engine_cc"]:
            why += f", {b['engine_cc']} cc"
        if max_on_road_price and price > max_on_road_price:
            why += ", slightly above budget"
        picks.append((rank, {"bike": _name(b), "type": b["type"], "on_road_from": price, "why": why}))
    best = [p for _, p in sorted(picks, key=lambda x: x[0])[:3]]
    return {"recommendations": best} if best else {"error": "Nothing in stock fits; ask about budget or offer a callback."}


def bike_details(bike: str) -> dict:
    """Full detail for one bike, with on-road price per variant and colours in stock."""
    b = find_bike(bike)
    if not b:
        return {"error": f"No bike named {bike!r}. Available: {', '.join(x['model'] for x in BIKES)}"}
    return {
        "bike": _name(b), "type": b["type"], "engine_cc": b["engine_cc"] or None,
        "mileage_kmpl": b.get("mileage_kmpl"), "range_km": b.get("range_km"),
        "variants": [{"name": v["name"], "on_road": on_road(v["ex_showroom"])} for v in b["variants"]],
        "colours_in_stock": [c for c, n in b["stock"].items() if n],
        "colours_out_of_stock": [c for c, n in b["stock"].items() if not n],
        "offers": [o["text"] for o in SHOWROOM["offers"] if o["brand"] == b["brand"]],
    }


def emi_quote(bike: str, down_payment: int, months: int, variant: str = "") -> dict:
    """EMI for the named variant (or the base variant) at the showroom's loan rate."""
    b = find_bike(bike)
    if not b:
        return {"error": f"No bike named {bike!r}."}
    v = next((v for v in b["variants"] if variant and variant.lower() in v["name"].lower()), b["variants"][0])
    price = on_road(v["ex_showroom"])
    if down_payment >= price:
        return {"error": "Down payment covers the full price; no loan needed.", "on_road": price}
    rate = SHOWROOM["loan_interest_rate_pct"]
    return {"bike": f"{_name(b)} {v['name']}", "on_road": price, "down_payment": down_payment,
            "months": months, "interest_rate_pct": rate, "emi": emi(price - down_payment, months, rate)}


def depreciation(age_years: float) -> float:
    """Insurance (IDV) depreciation by age, extended by 5 points a year past five years, capped at 85%."""
    for limit, pct in ((0.5, 5), (1, 15), (2, 20), (3, 30), (4, 40), (5, 50)):
        if age_years < limit:
            return pct / 100
    return min(0.85, 0.5 + 0.05 * (age_years - 5))


def exchange_estimate(old_bike: str, year: int, km: int, condition: str, price_when_new: int = 0) -> dict:
    """Rough exchange range: IDV-style depreciation, condition, heavy-use penalty, then a dealer margin (assumed 10%)."""
    b = find_bike(old_bike)
    new = price_when_new or (_from_price(b) if b else 0)
    if not new:
        return {"error": "Model not in our list. Ask roughly what it cost when new and call again with price_when_new."}
    age = max(0, date.today().year - year)
    value = new * (1 - depreciation(age)) * CONDITION[condition] * 0.9
    if km > 12000 * max(age, 1):
        value *= 0.9  # more than ~12,000 km a year counts as heavy use
    low, high = (int(round(value * f, -3)) for f in (0.9, 1.1))
    bonus = [o["text"] for o in SHOWROOM["offers"] if "exchange" in o["text"].lower()]
    return {"estimate_low": max(low, 0), "estimate_high": max(high, 0), "age_years": age, "exchange_offers": bonus,
            "note": "Rough guide only; final value after inspection at the showroom.",
            "bring": "RC, insurance, PUC, ID proof; bank NOC if the old bike had a loan"}


def book_test_ride(phone: str, name: str, bike: str, date: str, slot: str, caller_confirmed: bool = False) -> dict:
    """Reserve a test ride slot; one booking per bike per slot."""
    if not caller_confirmed:
        return {"error": "Not booked. Read back name, bike, date and time, get a yes, then call again with caller_confirmed true."}
    b = find_bike(bike)
    if not b:
        return {"error": f"No bike named {bike!r}."}
    if not any(b["stock"].values()):
        return {"error": "That bike has no demo unit in stock right now."}
    if date < _today():
        return {"error": f"{date} is in the past. Today is {_today()}."}
    try:
        ride_id = insert("test_rides", phone=phone, name=name, bike_id=b["id"], date=date, slot=slot)
    except sqlite3.IntegrityError:
        return {"error": f"{slot} on {date} is taken for {b['model']}. Offer another slot."}
    notify_owner(f"Test ride booked: {name}, {_name(b)}, {date} {slot}")
    return {"booking_id": ride_id, "bike": _name(b), "date": date, "slot": slot,
            "bring": "driving licence", "address": SHOWROOM["address"]}


def my_test_rides(phone: str) -> dict:
    """Upcoming test rides booked by this caller."""
    rides = rows("SELECT id AS booking_id, bike_id, date, slot FROM test_rides WHERE phone=? AND date>=? ORDER BY date, slot",
                 phone, _today())
    return {"test_rides": rides} if rides else {"error": "No upcoming test rides for this caller."}


def change_test_ride(phone: str, booking_id: int, date: str, slot: str, caller_confirmed: bool = False) -> dict:
    """Move a booking; only the caller who made it can change it."""
    if not caller_confirmed:
        return {"error": "Not changed. Read back the new date and time, get a yes, then call again with caller_confirmed true."}
    if date < _today():
        return {"error": f"{date} is in the past. Today is {_today()}."}
    try:
        n = execute("UPDATE test_rides SET date=?, slot=? WHERE id=? AND phone=?", date, slot, booking_id, phone)
    except sqlite3.IntegrityError:
        return {"error": f"{slot} on {date} is taken for that bike. Offer another slot."}
    return {"changed": True, "booking_id": booking_id, "date": date, "slot": slot} if n else \
        {"error": "No such booking for this caller. Use my_test_rides."}


def cancel_test_ride(phone: str, booking_id: int, caller_confirmed: bool = False) -> dict:
    """Cancel a booking; only the caller who made it can cancel it."""
    if not caller_confirmed:
        return {"error": "Not cancelled. Confirm with the caller first, then call again with caller_confirmed true."}
    n = execute("DELETE FROM test_rides WHERE id=? AND phone=?", booking_id, phone)
    return {"cancelled": True} if n else {"error": "No such booking for this caller. Use my_test_rides."}


def _contact(phone: str, contact: str) -> str | None:
    """The number staff should call: what the caller gave, else the number they are calling from."""
    contact = contact.strip()
    return contact or (phone if phone.startswith("+") else None)


def notify_when_in_stock(phone: str, bike: str, name: str, colour: str = "", contact: str = "") -> dict:
    """Waitlist entry for an out-of-stock bike or colour."""
    b = find_bike(bike)
    if not b:
        return {"error": f"No bike named {bike!r}."}
    in_stock = [c for c, n in b["stock"].items() if n and (not colour or colour.lower() in c.lower())]
    if in_stock:
        return {"error": f"Already in stock: {', '.join(in_stock)}. No waitlist needed."}
    if not (number := _contact(phone, contact)):
        return {"error": "Ask the caller for their phone number first."}
    insert("waitlist", phone=phone, name=name, contact=number, bike_id=b["id"], colour=colour)
    return {"waitlisted": True, "bike": _name(b), "colour": colour or "any", "promise": "Staff will call when it arrives."}


def request_callback(phone: str, name: str, reason: str, contact: str = "", preferred_time: str = "") -> dict:
    """Ask a salesperson to call the caller back; the owner is alerted."""
    if not (number := _contact(phone, contact)):
        return {"error": "Ask the caller for their phone number first."}
    insert("callbacks", phone=phone, name=name, contact=number, reason=reason, preferred_time=preferred_time)
    notify_owner(f"Callback for {name}: {reason} ({preferred_time or 'any time'})")
    return {"callback_requested": True, "when": preferred_time or "within working hours"}


def send_sms(phone: str, text: str) -> dict:
    """Text the caller at the number they are calling from."""
    if not phone.startswith("+"):
        return {"error": "Their number is hidden, so you cannot text them. Tell them the details to note down."}
    if not _sms(phone, text):
        return {"error": "The text did not go through. Say so, and tell them the details to note down."}
    return {"sent": True}


def _today() -> str:
    """Today as YYYY-MM-DD."""
    return date.today().isoformat()


def _sms(to: str, body: str) -> bool:
    """Send one SMS via Twilio and say whether Twilio took it; skipped when Twilio isn't configured."""
    sid, token, sender = (os.environ.get(k) for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER"))
    if not (sid and token and sender and to.startswith("+")):
        print(f"[sms skipped -> ...{to[-4:]}] {body}")
        return False
    from twilio.rest import Client
    try:
        Client(sid, token).messages.create(to=to, from_=sender, body=body)
        return True
    except Exception as e:  # no balance or unverified number must not break a booking mid-call
        print(f"[sms failed -> ...{to[-4:]}] {e!r}")
        return False


def notify_owner(body: str) -> None:
    if owner := os.environ.get("OWNER_PHONE"):
        _sms(owner, body)


PLAIN = {f.__name__: f for f in (search_bikes, recommend_bikes, bike_details, emi_quote, exchange_estimate)}
PER_CALLER = {f.__name__: f for f in (book_test_ride, my_test_rides, change_test_ride, cancel_test_ride,
                                      notify_when_in_stock, request_callback, send_sms)}  # take the caller's id first


async def run(name: str, args: dict, phone: str) -> dict | list:
    """Dispatch a data tool by name. Database and network work runs in a thread so the call loop stays responsive."""
    if name in PLAIN:
        return PLAIN[name](**args)
    if name in PER_CALLER:
        return await asyncio.to_thread(PER_CALLER[name], phone, **args)
    raise ValueError(f"unknown tool {name}")


def caller_context(phone: str) -> str:
    """What Maya knows about this caller before they speak."""
    history = caller_history(phone)
    channel = ("You have the number they are calling from." if phone.startswith("+")
               else "Their number is hidden: ask for one before request_callback or notify_when_in_stock, and repeat it back digit by digit.")
    if not history:
        return f"{channel} New caller."
    return (f"{channel} Returning caller. What we remember (newest first): " + json.dumps(history, ensure_ascii=False)
            + "\nGreet them by name if known and pick up where they left off, without reading this back to them. If you know their language, move to it after the greeting instead of asking.")

"""Tools the voice agent can call: inventory lookup, finance, bookings, leads, SMS, and call control."""

import asyncio
import os
import sqlite3
from datetime import date

from motodesk.store import BIKES, SHOWROOM, caller_history, find_bike, insert

LANGUAGES = {"en-IN": "English", "hi-IN": "Hindi", "ta-IN": "Tamil"}
CALL_CONTROL = {"switch_language", "transfer_to_staff", "end_call"}  # handled by the agent, not here


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


SCHEMAS = [
    {"type": "function", "strict": False, "name": "search_bikes", "description": "Find bikes in the showroom by brand, type, or on-road budget. Use for open questions like 'scooters under 1 lakh'.",
     "parameters": _obj({
         "brand": {"type": "string", "description": "e.g. Honda, TVS, Royal Enfield"},
         "type": {"type": "string", "enum": ["scooter", "commuter", "sports", "cruiser", "electric scooter"]},
         "max_on_road_price": {"type": "integer", "description": "Budget in rupees, on-road"},
         "in_stock_only": {"type": "boolean"}}, [])},
    {"type": "function", "strict": False, "name": "bike_details", "description": "Variants, on-road prices, colours in stock, mileage or range for one bike.",
     "parameters": _obj({"bike": {"type": "string", "description": "Model name as the caller said it"}}, ["bike"])},
    {"type": "function", "strict": False, "name": "emi_quote", "description": "Monthly EMI for a bike variant given down payment and tenure.",
     "parameters": _obj({
         "bike": {"type": "string"}, "variant": {"type": "string"},
         "down_payment": {"type": "integer", "description": "Rupees"},
         "months": {"type": "integer", "enum": [12, 18, 24, 36]}}, ["bike", "down_payment", "months"])},
    {"type": "function", "strict": False, "name": "book_test_ride", "description": "Book a test ride slot. Confirm name, bike, date and slot with the caller first.",
     "parameters": _obj({
         "name": {"type": "string"}, "bike": {"type": "string"},
         "date": {"type": "string", "description": "YYYY-MM-DD"},
         "slot": {"type": "string", "enum": SHOWROOM["test_ride_slots"]}}, ["name", "bike", "date", "slot"])},
    {"type": "function", "strict": False, "name": "save_lead", "description": "Record what the caller wants so the sales team can follow up. Call once before the call ends if they showed any buying interest.",
     "parameters": _obj({
         "name": {"type": "string"}, "interest": {"type": "string", "description": "Bikes or needs discussed"},
         "budget": {"type": "string"}, "temperature": {"type": "string", "enum": ["hot", "warm", "cold"]},
         "notes": {"type": "string", "description": "Exchange, finance, timeline, objections"}}, ["interest", "temperature"])},
    {"type": "function", "strict": False, "name": "send_sms", "description": "Text the caller a short summary (bike, price, booking, address). Offer it; send only if they agree.",
     "parameters": _obj({"text": {"type": "string", "description": "Under 300 characters, plain text"}}, ["text"])},
    {"type": "function", "strict": False, "name": "switch_language", "description": "Switch speech recognition and voice to the caller's language. Use as soon as they speak or ask for Hindi or Tamil.",
     "parameters": _obj({"language": {"type": "string", "enum": list(LANGUAGES)}}, ["language"])},
    {"type": "function", "strict": False, "name": "transfer_to_staff", "description": "Hand the call to a human salesperson. Use when asked for a person, for negotiation beyond listed offers, or complaints.",
     "parameters": _obj({"reason": {"type": "string"}}, ["reason"])},
    {"type": "function", "strict": False, "name": "end_call", "description": "Hang up after saying goodbye, when the caller is done.",
     "parameters": _obj({}, [])},
]


def on_road(ex_showroom: int) -> int:
    """Approximate on-road price: ex-showroom plus RTO and insurance."""
    return int(round(ex_showroom * (1 + SHOWROOM["rto_insurance_pct"] / 100), -2))


def emi(principal: float, months: int, rate_pct: float) -> int:
    """Standard reducing-balance EMI."""
    r = rate_pct / 1200
    return round(principal * r * (1 + r) ** months / ((1 + r) ** months - 1))


def search_bikes(brand: str = "", type: str = "", max_on_road_price: int = 0, in_stock_only: bool = True) -> list[dict]:
    """Bikes matching all given filters, cheapest first."""
    out = []
    for b in BIKES:
        price = on_road(min(v["ex_showroom"] for v in b["variants"]))
        if brand and brand.lower() not in b["brand"].lower():
            continue
        if type and type != b["type"]:
            continue
        if max_on_road_price and price > max_on_road_price:
            continue
        if in_stock_only and not any(b["stock"].values()):
            continue
        out.append({"bike": f"{b['brand']} {b['model']}", "type": b["type"], "on_road_from": price})
    return sorted(out, key=lambda x: x["on_road_from"])


def bike_details(bike: str) -> dict:
    """Full detail for one bike, with on-road price per variant and colours in stock."""
    b = find_bike(bike)
    if not b:
        return {"error": f"No bike named {bike!r}. Available: {', '.join(x['model'] for x in BIKES)}"}
    return {
        "bike": f"{b['brand']} {b['model']}", "type": b["type"], "engine_cc": b["engine_cc"] or None,
        "mileage_kmpl": b.get("mileage_kmpl"), "range_km": b.get("range_km"),
        "variants": [{"type": "function", "strict": False, "name": v["name"], "on_road": on_road(v["ex_showroom"])} for v in b["variants"]],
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
    return {"bike": f"{b['brand']} {b['model']} {v['name']}", "on_road": price, "down_payment": down_payment,
            "months": months, "interest_rate_pct": rate, "emi": emi(price - down_payment, months, rate)}


def book_test_ride(phone: str, name: str, bike: str, date: str, slot: str) -> dict:
    """Reserve a test ride slot; one booking per bike per slot."""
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
    _notify_owner(f"Test ride booked: {name} ({phone}), {b['brand']} {b['model']}, {date} {slot}")
    return {"booking_id": ride_id, "bike": f"{b['brand']} {b['model']}", "date": date, "slot": slot,
            "bring": "driving licence", "address": SHOWROOM["address"]}


def save_lead(phone: str, interest: str, temperature: str, name: str = "", budget: str = "", notes: str = "") -> dict:
    """Store a sales lead for follow-up."""
    lead_id = insert("leads", phone=phone, name=name, interest=interest, budget=budget, temperature=temperature, notes=notes)
    if temperature == "hot":
        _notify_owner(f"Hot lead: {name or 'caller'} ({phone}) - {interest}. {notes}")
    return {"lead_id": lead_id}


def _today() -> str:
    return date.today().isoformat()


def _sms(to: str, body: str) -> None:
    """Send one SMS via Twilio; silently skipped when Twilio isn't configured (text mode)."""
    sid, token, sender = (os.environ.get(k) for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER"))
    if not (sid and token and sender and to.startswith("+")):
        print(f"[sms skipped -> {to}] {body}")
        return
    from twilio.rest import Client
    Client(sid, token).messages.create(to=to, from_=sender, body=body)


def _notify_owner(body: str) -> None:
    if owner := os.environ.get("OWNER_PHONE"):
        _sms(owner, body)


async def run(name: str, args: dict, phone: str) -> dict | list:
    """Dispatch a data tool by name. Blocking work runs in a thread so the call loop stays responsive."""
    if name == "search_bikes":
        return search_bikes(**args)
    if name == "bike_details":
        return bike_details(**args)
    if name == "emi_quote":
        return emi_quote(**args)
    if name == "book_test_ride":
        return await asyncio.to_thread(book_test_ride, phone, **args)
    if name == "save_lead":
        return await asyncio.to_thread(save_lead, phone, **args)
    if name == "send_sms":
        await asyncio.to_thread(_sms, phone, args["text"])
        return {"sent": True}
    raise ValueError(f"unknown tool {name}")


def caller_context(phone: str) -> str:
    """One line about a returning caller, or empty for a new one."""
    history = caller_history(phone)
    return f"Returning caller. Earlier contact: {history}" if history else "New caller."

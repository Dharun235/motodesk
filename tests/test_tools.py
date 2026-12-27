"""Tools and store: pure logic, no network."""

from datetime import date, timedelta

from motodesk import tools
from motodesk.store import find_bike, insert


def test_find_bike_handles_spoken_names():
    assert find_bike("activa")["id"] == "honda-activa"
    assert find_bike("Royal Enfield Classic 350")["id"] == "re-classic-350"
    assert find_bike("tvs jupiter")["id"] == "tvs-jupiter"
    assert find_bike("lamborghini") is None


def test_search_filters_and_sorts():
    scooters = tools.search_bikes(type="scooter", max_on_road_price=100000)
    prices = [s["on_road_from"] for s in scooters]
    assert scooters and prices == sorted(prices) and max(prices) <= 100000
    assert all("TVS" in s["bike"] for s in tools.search_bikes(brand="tvs"))


def test_details_splits_stock():
    d = tools.bike_details("Activa")
    assert "Rebel Red" in d["colours_out_of_stock"] and "Decent Blue" in d["colours_in_stock"]
    assert "error" in tools.bike_details("nonexistent")


def test_emi_matches_formula():
    q = tools.emi_quote("Splendor Plus", down_payment=20000, months=12)
    assert q["emi"] == tools.emi(q["on_road"] - 20000, 12, q["interest_rate_pct"])
    assert tools.emi(120000, 12, 0.0001) == round(120000 / 12)


def test_test_ride_rejects_double_booking_and_past_dates():
    day = (date.today() + timedelta(days=1)).isoformat()
    assert "error" in tools.book_test_ride("+911", "Ravi", "Pulsar 150", day, "11:00")  # not confirmed by caller
    ok = tools.book_test_ride("+911", "Ravi", "Pulsar 150", day, "11:00", caller_confirmed=True)
    assert "booking_id" in ok
    assert "error" in tools.book_test_ride("+912", "Anu", "Pulsar 150", day, "11:00", caller_confirmed=True)
    assert "error" in tools.book_test_ride("+912", "Anu", "Pulsar 150", "2000-01-01", "11:00", caller_confirmed=True)


def test_returning_caller_is_recognised():
    insert("calls", phone="+919999", name="Ravi", interest="Ntorq 125", summary="Asked about Ntorq EMI.")
    assert "Returning caller" in tools.caller_context("+919999")
    assert tools.caller_context("+910000").endswith("New caller.")
    assert "number is hidden" in tools.caller_context("anonymous")


def test_only_the_booker_can_change_or_cancel():
    day = (date.today() + timedelta(days=2)).isoformat()
    ride = tools.book_test_ride("hidden-a", "Kavya", "Ntorq", day, "15:00", caller_confirmed=True)["booking_id"]
    assert tools.my_test_rides("hidden-a")["test_rides"][0]["booking_id"] == ride
    assert "error" in tools.cancel_test_ride("hidden-b", ride, caller_confirmed=True)
    assert "error" in tools.change_test_ride("hidden-a", ride, day, "16:00")  # not confirmed
    assert tools.change_test_ride("hidden-a", ride, day, "16:00", caller_confirmed=True)["slot"] == "16:00"
    assert tools.cancel_test_ride("hidden-a", ride, caller_confirmed=True) == {"cancelled": True}
    assert "error" in tools.my_test_rides("hidden-a")


def test_recommend_fits_need_and_budget():
    picks = tools.recommend_bikes("family or shared use", max_on_road_price=110000)["recommendations"]
    assert picks and all(p["type"] in ("scooter", "electric scooter") for p in picks)
    assert all(p["on_road_from"] <= 121000 for p in picks)
    assert tools.recommend_bikes("daily city commute", prefer_electric=True)["recommendations"][0]["type"] == "electric scooter"


def test_exchange_estimate_falls_with_age_and_condition():
    year = date.today().year
    newer = tools.exchange_estimate("Splendor Plus", year - 1, 8000, "good")
    older = tools.exchange_estimate("Splendor Plus", year - 6, 60000, "poor")
    assert newer["estimate_low"] < newer["estimate_high"]
    assert older["estimate_high"] < newer["estimate_low"]
    assert "error" in tools.exchange_estimate("Yamaha RX100", 1996, 90000, "average")
    assert tools.exchange_estimate("Bajaj Chetak 1998", 1998, 90000, "average", price_when_new=30000)["estimate_high"] > 0


def test_waitlist_callback_and_sms_need_a_number_on_web():
    assert "error" in tools.notify_when_in_stock("hidden-x", "Activa", "Meena", colour="Decent Blue")  # in stock already
    assert "error" in tools.notify_when_in_stock("hidden-x", "Activa", "Meena", colour="Rebel Red")  # no number yet
    assert tools.notify_when_in_stock("hidden-x", "Activa", "Meena", colour="Rebel Red", contact="9876543210")["waitlisted"]
    assert tools.request_callback("+919000", "Arun", "discount on Classic")["callback_requested"]
    assert "error" in tools.request_callback("hidden-x", "Arun", "discount")
    assert "error" in tools.send_sms("hidden-x", "hello")


def test_a_text_is_only_called_sent_when_twilio_took_it(monkeypatch):
    monkeypatch.setattr(tools, "_sms", lambda to, body: False)
    assert "error" in tools.send_sms("+919000", "hello")
    monkeypatch.setattr(tools, "_sms", lambda to, body: True)
    assert tools.send_sms("+919000", "hello") == {"sent": True}

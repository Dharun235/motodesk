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
    ok = tools.book_test_ride("+911", "Ravi", "Pulsar 150", day, "11:00")
    assert "booking_id" in ok
    assert "error" in tools.book_test_ride("+912", "Anu", "Pulsar 150", day, "11:00")
    assert "error" in tools.book_test_ride("+912", "Anu", "Pulsar 150", "2000-01-01", "11:00")


def test_returning_caller_is_recognised():
    insert("calls", phone="+919999", name="Ravi", interest="Ntorq 125", summary="Asked about Ntorq EMI.")
    assert tools.caller_context("+919999").startswith("Returning caller")
    assert tools.caller_context("+910000") == "New caller."

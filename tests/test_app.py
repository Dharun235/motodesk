"""HTTP surface: Twilio webhook and Media Streams socket, call limits, owner dashboard."""


from fastapi.testclient import TestClient

from motodesk import app as app_module

client = TestClient(app_module.app)


def test_voice_returns_stream_twiml():
    r = client.post("/voice", data={"From": "+15550001111"})
    assert '<Stream url="wss://testserver/stream">' in r.text and 'value="+15550001111"' in r.text


def test_voice_outbound_call_is_about_the_person_we_rang():
    r = client.post("/voice", data={"From": "+19895642448", "To": "+919800000003", "Direction": "outbound-api"})
    assert 'value="+919800000003"' in r.text


def test_voice_refuses_callers_over_their_daily_limit(monkeypatch):
    monkeypatch.setattr(app_module, "person_seconds", app_module.Counter({(app_module.quota_day(), "+15550002222"): 10**6}))
    r = client.post("/voice", data={"From": "+15550002222"})
    assert "<Hangup/>" in r.text and "<Stream" not in r.text


def test_phone_stream_books_talk_time(monkeypatch):
    seen = {}

    class FakeCall:
        def __init__(self, phone, emit, max_seconds=0, about=""):
            seen.update(phone=phone, max_seconds=max_seconds, about=about)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def say(self, text):
            pass

    monkeypatch.setattr(app_module, "Call", FakeCall)
    monkeypatch.setattr(app_module, "person_seconds", app_module.Counter())
    with client.websocket_connect("/stream") as ws:
        ws.send_json({"event": "start", "start": {"streamSid": "S", "callSid": "C", "customParameters": {"from": "+15550003333"}}})
        ws.send_json({"event": "stop"})
    assert seen["phone"] == "+15550003333" and 0 < seen["max_seconds"] <= app_module.MAX_CALL_SECONDS
    assert "Call limits" in seen["about"] and app_module.live_calls == 0
    assert (app_module.quota_day(), "+15550003333") in app_module.person_seconds


def test_admit_limits_per_caller_and_concurrency(monkeypatch):
    monkeypatch.setattr(app_module, "CALLS_PER_DAY", 2)
    assert app_module.admit("+911") and app_module.admit("+911") and not app_module.admit("+911")
    assert app_module.admit("+912")  # every caller has their own allowance
    monkeypatch.setattr(app_module, "live_calls", app_module.MAX_CONCURRENT)
    assert not app_module.admit("+913")
    monkeypatch.setattr(app_module, "live_calls", 0)
    monkeypatch.setattr(app_module, "seconds_used", app_module.Counter({app_module.quota_day(): 10**6}))
    assert not app_module.admit("+914")  # the day's total is used up


def test_home_shows_the_number(monkeypatch):
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550001234")
    assert "tel:+15550001234" in client.get("/").text


def test_leads_requires_password():
    assert client.get("/leads").status_code == 401

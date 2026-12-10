"""HTTP surface: talk page, Twilio Media Streams TwiML, browser socket, dashboard auth."""


from fastapi.testclient import TestClient

from motodesk import app as app_module

client = TestClient(app_module.app)


def test_page_is_served():
    assert "Talk to Maya" in client.get("/").text


def test_voice_returns_stream_twiml():
    r = client.post("/voice", data={"From": "+15550001111"})
    assert '<Stream url="wss://testserver/stream">' in r.text and 'value="+15550001111"' in r.text


def test_browser_socket_bridges_audio_and_events(monkeypatch):
    got = []

    class FakeCall:
        def __init__(self, phone, emit, max_seconds=0):
            self.phone, self.emit = phone, emit

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def say(self, text):
            got.append(("say", self.phone, text[:20]))

        async def audio(self, pcm):
            got.append(("audio", len(pcm)))
            await self.emit("audio", b"\x01\x02")
            await self.emit("end", {"action": "end"})

    monkeypatch.setattr(app_module, "Call", FakeCall)
    with client.websocket_connect("/talk?id=abc") as ws:
        assert ws.receive_json()["type"] == "limit"
        ws.send_bytes(b"\x00" * 640)
        assert ws.receive_bytes() == b"\x01\x02"
        assert ws.receive_json() == {"type": "end", "data": {"action": "end"}}
    assert got[0][:2] == ("say", "web:abc") and ("audio", 640) in got


def test_admit_limits_per_visitor_and_concurrency(monkeypatch):
    monkeypatch.setattr(app_module, "CALLS_PER_DAY", 2)
    assert app_module.admit("id:a") is None and app_module.admit("id:a") is None
    assert "used today's calls" in app_module.admit("id:a")
    assert app_module.admit("id:b") is None  # another family member on the same WiFi has their own allowance
    monkeypatch.setattr(app_module, "person_seconds", app_module.Counter({(app_module.quota_day(), "id:c"): 10**6}))
    assert "your talk time" in app_module.admit("id:c")
    monkeypatch.setattr(app_module, "live_calls", app_module.MAX_CONCURRENT)
    assert "other calls" in app_module.admit("5.6.7.8")


def test_quota_reports_budget_and_calls_left(monkeypatch):
    monkeypatch.setattr(app_module, "DAILY_MINUTES", 100)
    monkeypatch.setattr(app_module, "seconds_used", app_module.Counter({app_module.quota_day(): 25 * 60}))
    monkeypatch.setattr(app_module, "PERSON_MINUTES", 20)
    monkeypatch.setattr(app_module, "person_seconds", app_module.Counter({(app_module.quota_day(), "id:me"): 5 * 60}))
    q = client.get("/quota?id=me").json()
    assert q["percent_left"] == 75 and q["minutes_left"] == 75
    assert q["my_minutes_left"] == 15 and q["my_percent_left"] == 75
    assert client.get("/quota", headers={"x-forwarded-for": "9.9.9.9, 10.0.0.1"}).json()["my_minutes_left"] == 20
    assert q["calls_left"] == app_module.CALLS_PER_DAY and "T00:00:00" in q["resets_at"]
    monkeypatch.setattr(app_module, "seconds_used", app_module.Counter({app_module.quota_day(): 100 * 60}))
    assert "used up" in app_module.admit("ip:9.9.9.9")


def test_accounts_gate_calls(monkeypatch):
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    assert client.get("/quota").json()["locked"] is True
    made = client.post("/signup", json={"username": "Amma", "password": "secret1"}).json()
    assert made["username"] == "amma" and made["token"]
    assert "taken" in client.post("/signup", json={"username": "amma", "password": "secret2"}).json()["error"]
    assert client.post("/login", json={"username": "amma", "password": "wrong1"}).json()["error"]
    tok = client.post("/login", json={"username": "amma", "password": "secret1"}).json()["token"]
    q = client.get("/quota", headers={"Authorization": f"Bearer {tok}"}).json()
    assert q["locked"] is False and q["username"] == "amma"
    with client.websocket_connect("/talk?id=x") as ws:
        ws.send_text('{"token": "forged.1.abc"}')
        assert ws.receive_json() == {"type": "busy", "data": "Please log in again."}


def test_signups_capped_per_ip(monkeypatch):
    monkeypatch.setattr(app_module, "signups", app_module.Counter({(app_module.quota_day(), "testclient"): 5}))
    assert "Too many" in client.post("/signup", json={"username": "spam1", "password": "secret1"}).json()["error"]


def test_leads_requires_password():
    assert client.get("/leads").status_code == 401

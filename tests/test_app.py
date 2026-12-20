"""HTTP surface: talk page, Twilio Media Streams TwiML, browser socket, dashboard auth."""


from fastapi.testclient import TestClient

from motodesk import app as app_module

client = TestClient(app_module.app)


def test_page_is_served():
    assert "மாயாவிடம் பேசுங்கள்" in client.get("/").text


def test_voice_returns_stream_twiml():
    r = client.post("/voice", data={"From": "+15550001111"})
    assert '<Stream url="wss://testserver/stream">' in r.text and 'value="+15550001111"' in r.text


def test_voice_refuses_callers_over_their_daily_limit(monkeypatch):
    monkeypatch.setattr(app_module, "person_seconds", app_module.Counter({(app_module.quota_day(), "tel:+15550002222"): 10**6}))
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
    assert "screen" not in seen["about"] and app_module.live_calls == 0
    assert (app_module.quota_day(), "tel:+15550003333") in app_module.person_seconds


def test_browser_socket_bridges_audio_and_events(monkeypatch):
    got = []

    class FakeCall:
        def __init__(self, phone, emit, max_seconds=0, about=""):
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
    assert "அழைப்புகள் முடிந்துவிட்டன" in app_module.admit("id:a")
    assert app_module.admit("id:b") is None  # another family member on the same WiFi has their own allowance
    monkeypatch.setattr(app_module, "person_seconds", app_module.Counter({(app_module.quota_day(), "id:c"): 10**6}))
    assert "உங்கள் இன்றைய பேச்சு நேரம்" in app_module.admit("id:c")
    monkeypatch.setattr(app_module, "live_calls", app_module.MAX_CONCURRENT)
    assert "வேற அழைப்புகளில்" in app_module.admit("5.6.7.8")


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
    assert "மொத்த பேச்சு நேரம்" in app_module.admit("ip:9.9.9.9")


def test_owner_creates_logins_and_calls_need_one(monkeypatch):
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "owner-pw")
    assert client.get("/quota").json()["locked"] is True
    assert client.post("/signup", json={"username": "x", "password": "secret1"}).status_code in (404, 405)  # no self sign-up
    form = {"username": "Amma", "password": "secret1"}
    assert client.post("/leads/users", data=form).status_code == 401
    assert client.post("/leads/users", data=form, auth=("o", "owner-pw"), headers={"origin": "https://evil.example"}).status_code == 403
    r = client.post("/leads/users", data=form, auth=("o", "owner-pw"), headers={"origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303 and "ok=amma" in r.headers["location"]
    assert "amma" in client.get("/leads", auth=("o", "owner-pw")).text
    assert client.post("/login", json={"username": "amma", "password": "wrong1"}).json()["error"]
    tok = client.post("/login", json={"username": "amma", "password": "secret1"}).json()["token"]
    q = client.get("/quota", headers={"Authorization": f"Bearer {tok}"}).json()
    assert q["locked"] is False and q["username"] == "amma"
    assert client.get("/mine", headers={"Authorization": f"Bearer {tok}"}).json() == {"test_rides": [], "callbacks": [], "waitlist": []}
    assert client.get("/mine").json() == {"error": "தயவுசெய்து உள்நுழையுங்கள்."}
    with client.websocket_connect("/talk?id=x") as ws:
        ws.send_text('{"token": "forged.1.abc"}')
        assert ws.receive_json() == {"type": "busy", "data": "மீண்டும் உள்நுழையுங்கள்."}


def test_catalog_lists_bikes_with_on_road_price():
    c = client.get("/catalog").json()
    activa = next(b for b in c["bikes"] if b["name"] == "Honda Activa")
    assert c["name"] and isinstance(c["photos"], list) and activa["from"] > 79000 and "Rebel Red" not in activa["colours"]  # out of stock colours hidden


def test_leads_requires_password():
    assert client.get("/leads").status_code == 401

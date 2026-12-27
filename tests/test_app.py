"""HTTP surface: the Agent Connect phone routes (signed /twiml and /ws), call limits, owner dashboard."""

import os
from collections import Counter

from fastapi.testclient import TestClient
from twilio.jwt.access_token import AccessToken
from twilio.request_validator import RequestValidator

from motodesk import app as app_module
from motodesk import browser, limits, voice
from motodesk.agent import MAX_CALL_SECONDS

client = TestClient(app_module.app)


def signed_post(path: str, form: dict):
    """POST like Twilio does: form-encoded, with an X-Twilio-Signature for our fake auth token."""
    signature = RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).compute_signature(f"http://testserver{path}", form)
    return client.post(path, data=form, headers={"X-Twilio-Signature": signature})


def test_twiml_rejects_unsigned_requests():
    assert client.post("/twiml", data={"From": "+15550001111"}).status_code == 403


def test_twiml_streams_the_call_to_maya():
    r = signed_post("/twiml", {"From": "+15550001111", "CallSid": "CA1"})
    assert r.status_code == 200 and '<Stream url="wss://testserver/ws">' in r.text
    assert 'name="person" value="+15550001111"' in r.text and 'value="in"' in r.text


def test_call_we_placed_is_about_the_person_we_rang():
    r = signed_post("/twiml", {"From": "+15550000000", "To": "+919800000003", "Direction": "outbound-api", "CallSid": "CA2"})
    assert 'value="+919800000003"' in r.text and 'value="out"' in r.text


def test_twiml_refuses_callers_over_their_daily_limit(monkeypatch):
    monkeypatch.setattr(limits, "person_seconds", Counter({(limits.quota_day(), "+15550002222"): 10**6}))
    r = signed_post("/twiml", {"From": "+15550002222", "CallSid": "CA3"})
    assert "<Hangup/>" in r.text and "<Stream" not in r.text


def test_media_stream_books_talk_time(monkeypatch):
    seen = {}

    class FakeCall:
        def __init__(self, phone, emit, max_seconds=0, about=""):
            seen.update(phone=phone, max_seconds=max_seconds, about=about)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def say(self, text):
            seen["hello"] = text

    monkeypatch.setattr(voice, "Call", FakeCall)
    monkeypatch.setattr(limits, "person_seconds", Counter())
    signature = RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).compute_signature("ws://testserver/ws", {})  # test client: no TLS
    with client.websocket_connect("/ws", headers={"X-Twilio-Signature": signature}) as ws:
        ws.send_json({"event": "start", "start": {"streamSid": "S", "callSid": "CA4",
                                                  "customParameters": {"person": "+15550003333", "greeting": "out"}}})
        ws.send_json({"event": "stop"})
    assert seen["phone"] == "+15550003333" and 0 < seen["max_seconds"] <= MAX_CALL_SECONDS
    assert "Call limits" in seen["about"] and seen["hello"] == voice.HELLO_OUT and limits.live_calls == 0
    assert (limits.quota_day(), "+15550003333") in limits.person_seconds


def test_admit_limits_per_caller_and_concurrency(monkeypatch):
    monkeypatch.setattr(limits, "CALLS_PER_DAY", 2)
    assert limits.admit("+911") and limits.admit("+911") and not limits.admit("+911")
    assert limits.admit("+912")  # every caller has their own allowance
    monkeypatch.setattr(limits, "live_calls", limits.MAX_CONCURRENT)
    assert not limits.admit("+913")
    monkeypatch.setattr(limits, "live_calls", 0)
    monkeypatch.setattr(limits, "seconds_used", Counter({limits.quota_day(): 10**6}))
    assert not limits.admit("+914")  # the day's total is used up


def test_health_and_home_show_the_phone_line(monkeypatch):
    assert client.get("/health").json()["phone"] is True
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550001234")
    assert "tel:+15550001234" in client.get("/").text


def test_leads_requires_password():
    assert client.get("/leads").status_code == 401


def test_talk_page_is_off_without_a_password():
    assert client.get("/talk").status_code == 404
    assert client.post("/talk/token", json={"password": ""}).status_code == 404


def test_talk_token_needs_the_password_and_only_dials_maya(monkeypatch):
    monkeypatch.setenv("TALK_PASSWORD", "bike")
    monkeypatch.setattr(browser, "WRONG_PASSWORD_DELAY", 0)
    monkeypatch.setattr(browser, "app_sid", lambda: "AP1")
    visitor = TestClient(app_module.app)
    assert visitor.get("/talk").status_code == 200
    assert visitor.post("/talk/token", json={"password": "car"}).status_code == 401

    def grants():
        jwt = visitor.post("/talk/token", json={"password": "bike"}).json()["token"]
        return AccessToken.from_jwt(jwt, os.environ["TWILIO_API_SECRET"]).payload["grants"]

    first = grants()
    assert first["voice"]["outgoing"]["application_sid"] == "AP1" and "incoming" not in first["voice"]
    assert first["identity"].startswith("web-") and grants()["identity"] == first["identity"]  # same browser, same caller


def test_browser_call_is_limited_like_a_phone_call():
    r = signed_post("/twiml", {"From": "client:web-0123456789abcdef", "To": "", "Direction": "inbound", "CallSid": "CA5"})
    assert 'name="person" value="client:web-0123456789abcdef"' in r.text


def test_spend_alert_stops_calls_for_the_day(monkeypatch):
    monkeypatch.setattr(limits, "spend_stop", None)
    assert client.post("/spend", data={"UsageCategory": "totalprice"}).status_code == 403 and limits.admit("+921")
    assert signed_post("/spend", {"UsageCategory": "totalprice"}).status_code == 200
    assert not limits.admit("+921")

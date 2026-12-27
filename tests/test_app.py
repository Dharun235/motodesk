"""HTTP surface: the Agent Connect phone routes (signed /twiml and /ws), call limits, sign-in, call page, admin page."""

import asyncio
import json
import os
import re
from collections import Counter
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient
from twilio.jwt.access_token import AccessToken
from twilio.request_validator import RequestValidator

from motodesk import app as app_module
from motodesk import auth, browser, limits, voice
from motodesk.agent import MAX_CALL_SECONDS
from motodesk.store import insert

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


def test_health_and_info_show_the_phone_line(monkeypatch):
    assert client.get("/health").json()["phone"] is True and client.get("/health").json()["talk"] is False
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550001234")
    assert client.get("/info").json()["number"] == "+15550001234"
    for page in ("/", "/admin", "/talk", "/leads", "/static/common.js"):
        assert client.get(page).status_code == 200


def test_every_page_string_is_translated():
    source = (app_module.WEB / "common.js").read_text()
    blocks = re.findall(r"^  (en|ta|hi): \{(.*?)^  \},", source, re.S | re.M)
    keys = [set(re.findall(r"(\w+): '", body)) for _, body in blocks]
    assert len(keys) == 3 and keys[0] == keys[1] == keys[2]
    used = set(re.findall(r'data-t="(\w+)"', "".join((app_module.WEB / p).read_text() for p in ("index.html", "admin.html"))))
    assert used <= keys[0]


def sign_in(role: str, password: str) -> TestClient:
    visitor = TestClient(app_module.app)
    assert visitor.post(f"/login/{role}", json={"password": password}).status_code == 200
    return visitor


def test_sign_in_is_off_until_a_password_is_set():
    assert client.post("/login/admin", json={"password": ""}).status_code == 404
    assert client.get("/admin/data").status_code == 401 and client.post("/talk/token").status_code == 401


def test_each_password_opens_only_its_own_page(monkeypatch):
    monkeypatch.setenv("TALK_PASSWORD", "bike")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "owner")
    monkeypatch.setattr(auth, "WRONG_PASSWORD_DELAY", 0)
    monkeypatch.setattr(browser, "app_sid", lambda: "AP1")
    assert client.post("/login/admin", json={"password": "bike"}).status_code == 401
    guest, owner = sign_in("talk", "bike"), sign_in("admin", "owner")
    assert guest.post("/talk/token").status_code == 200 and guest.get("/admin/data").status_code == 401
    assert owner.get("/admin/data").status_code == 200 and owner.post("/talk/token").status_code == 401
    forged = TestClient(app_module.app, cookies={"motodesk_admin": f"9999999999.{'0' * 64}"})
    assert forged.get("/admin/data").status_code == 401
    monkeypatch.setenv("DASHBOARD_PASSWORD", "changed")
    assert owner.get("/admin/data").status_code == 401  # a new password signs everyone out
    monkeypatch.setenv("DASHBOARD_PASSWORD", "owner")
    owner.post("/logout/admin")
    assert owner.get("/admin/data").status_code == 401


def test_talk_token_only_dials_maya_and_remembers_the_browser(monkeypatch):
    monkeypatch.setenv("TALK_PASSWORD", "bike")
    monkeypatch.setattr(browser, "app_sid", lambda: "AP1")
    visitor = sign_in("talk", "bike")

    def grants():
        return AccessToken.from_jwt(visitor.post("/talk/token").json()["token"], os.environ["TWILIO_API_SECRET"]).payload["grants"]

    first = grants()
    assert first["voice"]["outgoing"]["application_sid"] == "AP1" and "incoming" not in first["voice"]
    assert first["identity"].startswith("web-") and grants()["identity"] == first["identity"]


def test_admin_can_have_maya_call_a_customer(monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "owner")
    rung = []

    async def ring(_channel, to):
        rung.append(to)

    monkeypatch.setattr(voice, "ring", ring)
    owner = sign_in("admin", "owner")
    assert owner.post("/admin/call", json={"to": "98765"}).status_code == 422
    assert owner.post("/admin/call", json={"to": "+919800000003"}).status_code == 200 and rung == ["+919800000003"]
    assert client.post("/admin/call", json={"to": "+919800000003"}).status_code == 401


def test_admin_data_survives_a_transcript_cut_short_by_sheets(monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "owner")
    insert("calls", phone="+1", language="Hindi", transcript='[["maya", "cut off he')
    call = sign_in("admin", "owner").get("/admin/data").json()["calls"][0]
    assert call["language"] == "Hindi" and call["transcript"] == []


def test_captions_arrive_in_order_and_joined(monkeypatch):
    sent = []
    messages = NS(create=lambda content: sent.append(json.loads(content)))
    monkeypatch.setattr(browser, "CAPTION_GAP", 0.01)

    async def main():
        captions = browser.Captions(NS(calls=lambda sid: NS(user_defined_messages=messages)), "CA9")
        for kind, data in (("said", "Hola, "), ("said", "soy Maya"), ("turn", None), ("heard", "Hola")):
            captions.add(kind, data)
        await asyncio.sleep(0.1)
        captions.close()

    asyncio.run(main())
    assert sent == [{"captions": [{"kind": "said", "data": "Hola, soy Maya"}, {"kind": "turn", "data": None},
                                  {"kind": "heard", "data": "Hola"}]}]


def test_browser_call_is_limited_like_a_phone_call():
    r = signed_post("/twiml", {"From": "client:web-0123456789abcdef", "To": "", "Direction": "inbound", "CallSid": "CA5"})
    assert 'name="person" value="client:web-0123456789abcdef"' in r.text


def test_spend_alert_stops_calls_for_the_day(monkeypatch):
    monkeypatch.setattr(limits, "spend_stop", None)
    assert client.post("/spend", data={"UsageCategory": "totalprice"}).status_code == 403 and limits.admit("+921")
    assert signed_post("/spend", {"UsageCategory": "totalprice"}).status_code == 200
    assert not limits.admit("+921")

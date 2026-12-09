"""HTTP routes and the Conversation Relay socket, with the LLM replaced by a stub."""

from fastapi.testclient import TestClient

from motodesk import agent
from motodesk import app as app_module

client = TestClient(app_module.app)


def test_voice_returns_conversation_relay_twiml():
    r = client.post("/voice", data={"From": "+911"})
    assert r.status_code == 200
    assert "<ConversationRelay" in r.text and 'code="ta-IN"' in r.text and "wss://" in r.text


def test_handoff_hangs_up_without_staff():
    r = client.post("/handoff", data={"HandoffData": '{"action": "transfer"}'})
    assert "<Hangup/>" in r.text


def test_relay_streams_reply(monkeypatch):
    async def fake_reply(self):
        await self.say("Hello caller")
        await self.send({"type": "text", "token": "", "last": True})

    monkeypatch.setattr(agent.Call, "_reply", fake_reply)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "setup", "callSid": "CA1", "from": "+911234"})
        ws.send_json({"type": "prompt", "voicePrompt": "hi", "last": True})
        assert ws.receive_json() == {"type": "text", "token": "Hello caller", "last": False}
        assert ws.receive_json()["last"] is True


def test_leads_requires_password():
    assert client.get("/leads").status_code == 401

"""Point the store at a throwaway database before any motodesk module is imported."""

import os
import tempfile

os.environ["MOTODESK_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
# A fake Twilio account, so the Agent Connect phone routes exist; tests sign their requests with this token.
os.environ.update(TWILIO_ACCOUNT_SID="AC" + "0" * 32, TWILIO_AUTH_TOKEN="test-token", TWILIO_API_KEY="SK" + "0" * 32,
                  TWILIO_API_SECRET="test-secret-long-enough-to-sign-tokens", TWILIO_PHONE_NUMBER="+15550000000", TWILIO_VOICE_PUBLIC_DOMAIN="testserver")
for key in ("OWNER_PHONE", "STAFF_PHONE", "DASHBOARD_PASSWORD", "TALK_PASSWORD", "GOOGLE_SERVICE_ACCOUNT_JSON", "SHEET_ID"):
    os.environ[key] = ""  # set (empty) so the developer's .env can't leak into tests via load_dotenv


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_twilio_network(monkeypatch):
    """The fake account above must never reach Twilio: any REST client a test builds fails fast instead."""
    import twilio.rest

    def refuse(*_a, **_k):
        raise RuntimeError("tests must not call Twilio")

    monkeypatch.setattr(twilio.rest, "Client", refuse)

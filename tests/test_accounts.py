"""Accounts: sign-up rules, password checks, and tamper-proof tokens."""

import time

from motodesk import accounts


def test_signup_and_login():
    assert accounts.signup("Ravi", "secret1") is None
    assert "taken" in accounts.signup("ravi", "other12")
    assert "Username" in accounts.signup("r", "secret1")
    assert "Password" in accounts.signup("meena", "123")
    assert accounts.check("RAVI ", "secret1") and not accounts.check("ravi", "wrong")
    assert not accounts.check("nobody", "secret1")


def test_tokens_reject_tampering_and_expiry(monkeypatch):
    accounts.signup("kavya", "secret1")
    tok = accounts.token("kavya")
    assert accounts.user(tok) == "kavya"
    name, expiry, sig = tok.rsplit(".", 2)
    assert accounts.user(f"ravi.{expiry}.{sig}") is None
    assert accounts.user("garbage") is None
    monkeypatch.setattr(time, "time", lambda: int(expiry) + 1)
    assert accounts.user(tok) is None

"""Accounts: sign-up rules, password checks, and tamper-proof tokens."""

import time

from motodesk import accounts


def test_create_reset_remove_and_login():
    assert accounts.save("Ravi", "secret1") is None
    assert "பயனர் பெயர்" in accounts.save("r", "secret1")
    assert "கடவுச்சொல்" in accounts.save("meena", "123")
    assert accounts.check("RAVI ", "secret1") and not accounts.check("ravi", "wrong")
    assert not accounts.check("nobody", "secret1")
    tok = accounts.token("ravi")
    assert accounts.save("ravi", "newpass1") is None  # reset keeps one account, new password works
    assert accounts.check("ravi", "newpass1") and not accounts.check("ravi", "secret1")
    accounts.remove("ravi")
    assert accounts.user(tok) is None and not accounts.check("ravi", "newpass1")


def test_tokens_reject_tampering_and_expiry(monkeypatch):
    accounts.save("kavya", "secret1")
    tok = accounts.token("kavya")
    assert accounts.user(tok) == "kavya"
    name, expiry, sig = tok.rsplit(".", 2)
    assert accounts.user(f"ravi.{expiry}.{sig}") is None
    assert accounts.user("garbage") is None
    monkeypatch.setattr(time, "time", lambda: int(expiry) + 1)
    assert accounts.user(tok) is None

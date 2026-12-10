"""Accounts: the owner creates usernames and passwords on the dashboard; people log in with them from any device.

Passwords are stored as salted scrypt hashes. A login returns a signed token (username, expiry, HMAC), so no
session table is needed and logins survive restarts as long as SESSION_SECRET stays the same.
"""

import hashlib
import hmac
import os
import re
import secrets
import time

from motodesk.store import execute, insert, rows

SECRET = (os.environ.get("SESSION_SECRET") or secrets.token_hex(32)).encode()  # unset: logins end on restart
TOKEN_DAYS = 90
USERNAME = re.compile(r"^[a-z0-9_.-]{3,30}$")


def _hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def clean(username: str) -> str:
    return username.strip().lower()


def save(username: str, password: str) -> str | None:
    """Create an account, or set a new password if it exists. Returns an error message, or None on success."""
    username = clean(username)
    if not USERNAME.match(username):
        return "பயனர் பெயர்: 3 முதல் 30 ஆங்கில எழுத்துகள், எண்கள், புள்ளி, கோடு அல்லது அடிக்கோடு மட்டும்."
    if len(password) < 6:
        return "கடவுச்சொல்: குறைந்தது 6 எழுத்துகள்."
    salt = secrets.token_hex(16)
    if not execute("UPDATE users SET salt=?, pw_hash=? WHERE username=?", salt, _hash(password, salt), username):
        insert("users", username=username, salt=salt, pw_hash=_hash(password, salt))
    return None


def remove(username: str) -> None:
    """Delete an account; its existing logins stop working at once (user() checks the account still exists)."""
    execute("DELETE FROM users WHERE username=?", clean(username))


def check(username: str, password: str) -> bool:
    """True if the password matches. Hashes even for unknown users so timing doesn't reveal which names exist."""
    found = rows("SELECT salt, pw_hash FROM users WHERE username=?", clean(username))
    salt, stored = (found[0]["salt"], found[0]["pw_hash"]) if found else (secrets.token_hex(16), "")
    return hmac.compare_digest(_hash(password, salt), stored) and bool(found)


def token(username: str) -> str:
    """Signed login token, valid for TOKEN_DAYS."""
    body = f"{clean(username)}.{int(time.time()) + TOKEN_DAYS * 86400}"
    return f"{body}.{hmac.new(SECRET, body.encode(), 'sha256').hexdigest()}"


def user(tok: str) -> str | None:
    """The username a token belongs to, or None if it is forged, expired, or the account no longer exists."""
    try:
        name, expiry, sig = tok.rsplit(".", 2)
    except ValueError:
        return None
    good = hmac.new(SECRET, f"{name}.{expiry}".encode(), "sha256").hexdigest()
    if not hmac.compare_digest(sig, good) or not expiry.isdigit() or int(expiry) < time.time():
        return None
    return name if rows("SELECT 1 FROM users WHERE username=?", name) else None

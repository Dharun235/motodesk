"""Password sign-in for the two web pages: "talk" (call Maya from a browser) and "admin" (leads and bookings).

A correct password sets a signed cookie for that role. It is signed with the password itself, so changing the
password in the environment signs everyone out. A role whose password is unset can't be signed in to.
"""

import asyncio
import hmac
import os
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

PASSWORDS = {"talk": "TALK_PASSWORD", "admin": "DASHBOARD_PASSWORD"}  # role -> environment variable
SESSION_SECONDS = 7 * 86400
WRONG_PASSWORD_DELAY = 1.0  # slows down guessing

router = APIRouter()


def enabled(role: str) -> bool:
    return bool(os.environ.get(PASSWORDS[role]))


def _sign(role: str, expires: str) -> str:
    return hmac.new(os.environ[PASSWORDS[role]].encode(), f"{role}.{expires}".encode(), "sha256").hexdigest()


def signed_in(request: Request, role: str) -> bool:
    """True if the request carries a valid, unexpired cookie for this role."""
    expires, _, signature = request.cookies.get(f"motodesk_{role}", "").partition(".")
    return (enabled(role) and expires.isdecimal() and int(expires) > time.time()
            and hmac.compare_digest(signature.encode(), _sign(role, expires).encode()))


def require(role: str):
    """A FastAPI dependency that answers 401 unless the caller is signed in as `role`."""
    def check(request: Request) -> None:
        if not signed_in(request, role):
            raise HTTPException(401)
    return check


def set_cookie(request: Request, response: Response, name: str, value: str, max_age: int) -> None:
    """A cookie only our own pages send and no script can read; HTTPS-only whenever the visitor came over HTTPS."""
    https = request.headers.get("X-Forwarded-Proto", request.url.scheme) == "https"
    response.set_cookie(name, value, max_age=max_age, httponly=True, samesite="strict", secure=https)


class Password(BaseModel):
    password: str


@router.post("/login/{role}")
async def login(role: str, body: Password, request: Request, response: Response) -> dict:
    if role not in PASSWORDS or not enabled(role):
        raise HTTPException(404)
    if not hmac.compare_digest(body.password.encode(), os.environ[PASSWORDS[role]].encode()):
        await asyncio.sleep(WRONG_PASSWORD_DELAY)
        raise HTTPException(401)
    expires = str(int(time.time()) + SESSION_SECONDS)
    set_cookie(request, response, f"motodesk_{role}", f"{expires}.{_sign(role, expires)}", SESSION_SECONDS)
    return {"ok": True}


@router.post("/logout/{role}")
def logout(role: str, response: Response) -> dict:
    if role in PASSWORDS:
        response.delete_cookie(f"motodesk_{role}")
    return {"ok": True}

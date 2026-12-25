"""Authentication and bounded per-actor rate limits for a single API process."""
from collections import OrderedDict, deque
from math import ceil
import os
import re
import secrets
from threading import Lock
import time
import hmac

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from .db import fail

ISSUER = "tomato-live"
AUDIENCE = "tomato-api"
security = HTTPBearer(auto_error=False)
_windows = OrderedDict()
_lock = Lock()


def validate_settings():
    if len(os.getenv("JWT_SECRET", "")) < 32 or not os.getenv("PAYMENT_WEBHOOK_SECRET"):
        raise RuntimeError("Set JWT_SECRET (32+ characters) and PAYMENT_WEBHOOK_SECRET or run init_demo.py.")
    if os.environ["JWT_SECRET"] == os.environ["PAYMENT_WEBHOOK_SECRET"]:
        raise RuntimeError("Payment and JWT secrets must be independent.")


def issue(subject, role, scope):
    now = int(time.time())
    return jwt.encode(dict(sub=subject, role=role, scope=scope, iat=now, exp=now + 86400,
                           iss=ISSUER, aud=AUDIENCE), os.environ["JWT_SECRET"], algorithm="HS256")


def limit(key, budget, seconds=60):
    with _lock:
        now = time.monotonic()
        hits = _windows.setdefault(key, deque())
        _windows.move_to_end(key)
        while len(_windows) > 20000:
            _windows.popitem(last=False)
        while hits and hits[0] <= now - seconds:
            hits.popleft()
        if len(hits) >= budget:
            retry = max(1, ceil(hits[0] + seconds - now))
            raise HTTPException(429, {"code": "RATE_LIMITED", "message": "Retry after the indicated interval."},
                                headers={"Retry-After": str(retry)})
        hits.append(now)


async def actor(request: Request, token: HTTPAuthorizationCredentials | None = Depends(security)):
    if token is None:
        fail(401, "NO_TOKEN", "Send an Authorization Bearer token.")
    try:
        claims = jwt.decode(token.credentials, os.environ["JWT_SECRET"], algorithms=["HS256"],
                            audience=AUDIENCE, issuer=ISSUER,
                            options={"require": ["sub","role","scope","exp","iat","iss","aud"]})
    except jwt.InvalidTokenError:
        fail(401, "INVALID_TOKEN", "Token invalid or expired.")
    name = request.scope["route"].name
    budget = {"ping": 90, "offers": 300, "track": 30, "support": 30, "ops": 60}.get(name, 1200)
    limit((claims["sub"], name), budget)
    return claims


def require(user, role, subject=None):
    if user["role"] != role or (subject is not None and user["sub"] != subject):
        fail(403, "FORBIDDEN", "This action is not available to this identity.")


def verify_signature(raw, header):
    match = re.fullmatch(r"t=([0-9]{1,12}),\s*v1=([0-9a-fA-F]{64})", header or "")
    if not match or abs(time.time() - int(match[1])) > 300:
        fail(401, "INVALID_SIGNATURE", "Invalid timestamp or signature.")
    signed = match[1].encode("ascii") + b"." + raw
    expected = hmac.digest(os.environ["PAYMENT_WEBHOOK_SECRET"].encode(), signed, "sha256")
    if not secrets.compare_digest(expected, bytes.fromhex(match[2])):
        fail(401, "INVALID_SIGNATURE", "Invalid timestamp or signature.")

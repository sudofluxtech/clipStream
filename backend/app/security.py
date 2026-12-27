"""Password hashing (Argon2id), JWTs, and a small per-process rate limiter.

Tokens carry the user's identity, so no replica needs a session or a database read to know who is
calling. That is what lets any replica serve any request.
"""
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from fastapi import Depends, Request

from .config import Settings
from .errors import ApiError, unauthorized

# OWASP's minimum Argon2id profile: 19 MiB keeps concurrent logins within a small instance's memory.
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
_DUMMY_HASH = _hasher.hash("not-a-real-password")
_COMMON = {"password", "password1", "password123", "qwerty123", "iloveyou", "letmein1", "12345678", "clipstream"}


@dataclass(frozen=True)
class Viewer:
    uid: str
    username: str


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored: str | None) -> bool:
    """Unknown users are checked against a dummy hash, so timing does not reveal which names exist."""
    try:
        return _hasher.verify(stored or _DUMMY_HASH, password) and stored is not None
    except (Argon2Error, InvalidHashError):
        return False


def password_problem(password: str, username: str, email: str) -> str | None:
    lowered = password.lower()
    if password.isdigit():
        return "This password is entirely numeric."
    if lowered in _COMMON:
        return "This password is too common."
    if username.lower() in lowered or email.split("@")[0].lower() in lowered:
        return "The password is too similar to your username or email."
    return None


def create_token(settings: Settings, viewer: Viewer, kind: str) -> str:
    lifetime = (
        timedelta(minutes=settings.jwt_access_minutes)
        if kind == "access"
        else timedelta(days=settings.jwt_refresh_days)
    )
    now = datetime.now(UTC)
    claims = {"sub": viewer.uid, "name": viewer.username, "type": kind, "iat": now, "exp": now + lifetime}
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def read_token(settings: Settings, token: str, kind: str) -> Viewer:
    try:
        claims = jwt.decode(
            token, settings.jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub", "name", "type"]}
        )
    except jwt.PyJWTError as exc:
        raise unauthorized("Token is invalid or expired.") from exc
    if claims["type"] != kind:
        raise unauthorized("Token is invalid or expired.")
    return Viewer(uid=claims["sub"], username=claims["name"])


async def optional_viewer(request: Request) -> Viewer | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return read_token(request.app.state.settings, token, "access")


async def current_viewer(viewer: Viewer | None = Depends(optional_viewer)) -> Viewer:
    if viewer is None:
        raise unauthorized()
    return viewer


def client_ip(request: Request) -> str:
    """The address added by our own proxy. Entries further left can be forged by the caller."""
    hops = request.app.state.settings.trusted_proxies
    chain = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
    if hops and len(chain) >= hops:
        # Azure Web App appends "ip:port"; the port changes per connection, so remove it.
        return re.sub(r"^(\d+\.\d+\.\d+\.\d+):\d+$", r"\1", chain[-hops])
    return request.client.host if request.client else "unknown"


class RateLimit:
    """Sliding-window limit per client IP, held in process memory.

    Limitation: each replica counts separately. A shared store such as Redis would make it global.
    """

    def __init__(self, calls: int, seconds: int):
        self.calls, self.seconds = calls, seconds
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    async def __call__(self, request: Request) -> None:
        if not request.app.state.settings.rate_limit_enabled:
            return
        now = time.monotonic()
        if len(self.hits) > 10_000:  # bound memory: forget clients with no recent calls
            self.hits = defaultdict(deque, {k: v for k, v in self.hits.items() if v and v[-1] > now - self.seconds})
        window = self.hits[client_ip(request)]
        while window and window[0] <= now - self.seconds:
            window.popleft()
        if len(window) >= self.calls:
            wait = max(1, int(window[0] + self.seconds - now))
            raise ApiError(429, {"detail": f"Too many requests. Try again in {wait} s."}, {"Retry-After": str(wait)})
        window.append(now)

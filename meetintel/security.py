import datetime as dt
import hashlib
import threading
import time
from collections import OrderedDict

import jwt
from fastapi import HTTPException
from pwdlib import PasswordHash
from sqlalchemy import select

from meetintel.models import Membership

passwords = PasswordHash.recommended()


def issue_token(user_id, settings):
    now = dt.datetime.now(dt.timezone.utc)
    return jwt.encode(
        {
            "sub": user_id,
            "iss": "meetintel",
            "aud": "meetintel-api",
            "iat": now,
            "exp": now + dt.timedelta(minutes=settings.token_minutes),
        },
        settings.jwt_secret,
        algorithm="HS256",
    )


def token_user(token, settings):
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            audience="meetintel-api",
            issuer="meetintel",
            options={"require": ["sub", "exp", "iat"]},
        )
        return claims["sub"]
    except jwt.InvalidTokenError as error:
        raise HTTPException(401, "Invalid or expired token") from error


def membership(session, user_id, workspace_id, roles=("viewer", "editor", "admin")):
    member = session.scalar(
        select(Membership).where(Membership.user_id == user_id, Membership.workspace_id == workspace_id)
    )
    if not member or member.role not in roles:
        # Do not disclose whether the workspace exists.
        raise HTTPException(404, "Workspace not found")
    return member


class RateLimiter:
    """Redis fixed window across instances; bounded in-process fallback for local mode."""

    def __init__(self, redis_url=""):
        self.redis = None
        if redis_url:
            from redis import Redis

            self.redis = Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        self.lock = threading.Lock()
        self.windows = OrderedDict()

    def check(self, key, limit, seconds):
        digest = hashlib.sha256(key.encode()).hexdigest()
        window = int(time.time() // seconds)
        key = f"meetintel:rate:{digest}:{window}"
        if self.redis:
            try:
                value = self.redis.eval(
                    "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return n",
                    1,
                    key,
                    seconds + 1,
                )
            except Exception as error:
                raise HTTPException(503, "Rate limiter unavailable") from error
        else:
            with self.lock:
                value = self.windows.pop(key, 0) + 1
                self.windows[key] = value
                while len(self.windows) > 10000:
                    self.windows.popitem(last=False)
        if value > limit:
            raise HTTPException(429, "Request limit exceeded", headers={"Retry-After": str(seconds)})

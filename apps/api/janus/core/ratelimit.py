"""Scan-creation rate limits (SPEC §10): N new scans per rolling hour per anonymous client IP or
per signed-in user, as a Redis sliding log.

One MULTI/EXEC per check (ZREMRANGEBYSCORE, ZADD, ZCARD, EXPIRE: 6 commands with MULTI and EXEC;
Upstash bills each; 2 more when refused). A
request over the limit removes its own entry again, so refused requests do not extend the wait.
Client IPs are never stored: keys use a salted SHA-256 of the address.
"""

from __future__ import annotations

import hashlib
import math
import time
import uuid
from dataclasses import dataclass
from typing import Any

from redis.exceptions import RedisError

WINDOW_S = 3600
KEY_PREFIX = "janus:rl"


class RateLimitUnavailableError(Exception):
    """Redis could not be reached: scan creation fails closed."""


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    limit: int
    used: int
    retry_after_s: int = 0


@dataclass(frozen=True)
class RateTicket:
    """A counted request; `refund` it if the scan is not created after all."""

    key: str
    member: str


def client_ip(peer: str | None, forwarded_for: str | None, trusted_hops: int) -> str:
    """The client address: the socket peer, or with `trusted_hops` proxies in front, the entry
    that the outermost trusted proxy appended to X-Forwarded-For (entries further left can be
    forged by the client)."""
    if trusted_hops > 0 and forwarded_for:
        hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
        if hops:
            return hops[max(0, len(hops) - trusted_hops)]
    return peer or "unknown"


def ip_key(ip: str, salt: str) -> str:
    digest = hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()[:32]
    return f"{KEY_PREFIX}:ip:{digest}"


def user_key(user_id: str) -> str:
    return f"{KEY_PREFIX}:user:{user_id}"


class RateLimiter:
    def __init__(self, redis: Any, *, window_s: int = WINDOW_S) -> None:
        self._redis = redis
        self._window_s = window_s

    async def hit(self, key: str, limit: int) -> tuple[RateDecision, RateTicket | None]:
        now = time.time()
        member = f"{now:.6f}:{uuid.uuid4().hex[:8]}"
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.zremrangebyscore(key, 0, now - self._window_s)
                pipe.zadd(key, {member: now})
                pipe.zcard(key)
                pipe.expire(key, self._window_s)
                _, _, used, _ = await pipe.execute()
            used = int(used)
            if used <= limit:
                return RateDecision(True, limit, used), RateTicket(key, member)
            await self._redis.zrem(key, member)
            oldest = await self._redis.zrange(key, 0, 0, withscores=True)
        except (RedisError, OSError, TimeoutError) as exc:
            raise RateLimitUnavailableError(type(exc).__name__) from exc
        retry = self._window_s
        if oldest:
            retry = math.ceil(float(oldest[0][1]) + self._window_s - now)
        return RateDecision(False, limit, used - 1, max(1, retry)), None

    async def refund(self, ticket: RateTicket) -> None:
        try:
            await self._redis.zrem(ticket.key, ticket.member)
        except (RedisError, OSError, TimeoutError):
            pass  # best effort: the entry expires with the window

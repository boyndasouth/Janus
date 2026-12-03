"""Rate limiting (core/ratelimit.py): client IP handling, and the sliding log on real Redis."""

from __future__ import annotations

import time
from typing import Any

import pytest
from redis.asyncio import Redis

from janus.core.ratelimit import (
    RateLimiter,
    RateLimitUnavailableError,
    client_ip,
    ip_key,
    user_key,
)


def test_client_ip_ignores_forwarded_for_without_trusted_proxies() -> None:
    assert client_ip("10.0.0.5", "1.2.3.4", 0) == "10.0.0.5"


def test_client_ip_takes_the_entry_the_trusted_proxy_appended() -> None:
    # The client forged the first entry; the proxy appended the real peer.
    assert client_ip("10.0.0.5", "6.6.6.6, 203.0.113.7", 1) == "203.0.113.7"
    assert client_ip("10.0.0.5", "6.6.6.6, 203.0.113.7, 10.1.1.1", 2) == "203.0.113.7"
    assert client_ip("10.0.0.5", "203.0.113.7", 3) == "203.0.113.7"  # fewer hops than expected
    assert client_ip(None, None, 1) == "unknown"


def test_keys_never_contain_the_raw_ip() -> None:
    key = ip_key("203.0.113.7", "salt")
    assert "203.0.113.7" not in key and key.startswith("janus:rl:ip:")
    assert key != ip_key("203.0.113.7", "other-salt")
    assert user_key("u1") == "janus:rl:user:u1"


@pytest.mark.redis
async def test_fourth_request_in_an_hour_is_refused(redis_client: Any) -> None:
    limiter = RateLimiter(redis_client)
    key = ip_key("203.0.113.7", "s")
    results = [await limiter.hit(key, 3) for _ in range(4)]
    assert [d.allowed for d, _ in results] == [True, True, True, False]
    denied, ticket = results[3]
    assert ticket is None and denied.used == 3
    assert 3590 <= denied.retry_after_s <= 3600
    assert await redis_client.zcard(key) == 3  # the refused request is not counted
    assert 3590 <= await redis_client.ttl(key) <= 3600


@pytest.mark.redis
async def test_refund_frees_a_slot(redis_client: Any) -> None:
    limiter = RateLimiter(redis_client)
    key = user_key("u-refund")
    tickets = [(await limiter.hit(key, 2))[1] for _ in range(2)]
    assert not (await limiter.hit(key, 2))[0].allowed
    assert tickets[0] is not None
    await limiter.refund(tickets[0])
    assert (await limiter.hit(key, 2))[0].allowed


@pytest.mark.redis
async def test_window_slides(redis_client: Any) -> None:
    limiter = RateLimiter(redis_client)
    key = ip_key("198.51.100.1", "s")
    now = time.time()
    # Three scans: two older than an hour, one 30 minutes ago.
    await redis_client.zadd(key, {"a": now - 4000, "b": now - 3700, "c": now - 1800})
    decision, _ = await limiter.hit(key, 3)
    assert decision.allowed and decision.used == 2
    decision, _ = await limiter.hit(key, 3)
    assert decision.allowed
    decision, _ = await limiter.hit(key, 3)
    assert not decision.allowed
    # The oldest counted entry is 30 minutes old: retry in about 30 minutes.
    assert 1790 <= decision.retry_after_s <= 1801


async def test_redis_down_fails_closed() -> None:
    redis = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.5)
    try:
        with pytest.raises(RateLimitUnavailableError):
            await RateLimiter(redis).hit(user_key("u"), 3)
    finally:
        await redis.aclose()

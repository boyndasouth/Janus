"""arq/Redis connection settings shared by the API (enqueue, rate limits) and the worker."""

from __future__ import annotations

from arq.connections import RedisSettings

from janus.core.config import Settings

JOB_NAME = "run_scan_job"


class QueueNotConfiguredError(RuntimeError):
    pass


def redis_settings(settings: Settings) -> RedisSettings:
    if not settings.redis_url:
        raise QueueNotConfiguredError("REDIS_URL is not set")
    rs = RedisSettings.from_dsn(settings.redis_url)
    # TLS to Upstash can take longer than arq's 1 s default to connect; fail fast otherwise.
    rs.conn_timeout = 5
    rs.conn_retries = 2
    rs.conn_retry_delay = 1
    return rs

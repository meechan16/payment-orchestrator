"""Everything Redis does: payment cache, rate limit, circuit breaker.

Redis is an optimisation here, never a source of truth. Every function degrades safely if it is down.
"""
import json
import logging
import time
from typing import Any

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from . import config
from .observability import REDIS_ERRORS

log = logging.getLogger("cache")


def connect(url):
    # Fail fast: the client's default retries would add seconds to every payment during a Redis outage.
    return redis.Redis.from_url(url, decode_responses=True, socket_timeout=0.5, socket_connect_timeout=0.5,
                                retry=Retry(NoBackoff(), 0))


r: Any = connect(config.REDIS_URL) if config.REDIS_URL else None  # REDIS_URL="" runs without Redis on purpose

# Only a newer version may replace a cached payment, so a slow reader cannot put stale data back.
_put: Any = r and r.register_script("""
local cur = redis.call('HGET', KEYS[1], 'v')
if cur and tonumber(cur) >= tonumber(ARGV[1]) then return 0 end
redis.call('HSET', KEYS[1], 'v', ARGV[1], 'body', ARGV[2])
redis.call('EXPIRE', KEYS[1], 60)
return 1""")


def _safe(default):
    def wrap(fn):
        def inner(*a, **k):
            if r is None:
                return default
            try:
                return fn(*a, **k)
            except redis.RedisError as e:
                REDIS_ERRORS.labels(fn.__name__).inc()
                log.warning("redis unavailable in %s: %s", fn.__name__, e)
                return default
        return inner
    return wrap


@_safe(False)
def ping():
    return bool(r.ping())


@_safe(None)
def get_payment(payment_id):
    body = r.hget(f"payment:{payment_id}", "body")
    return json.loads(body) if body else None


@_safe(None)
def put_payment(view):
    _put(keys=[f"payment:{view['id']}"], args=[view["version"], json.dumps(view)])


@_safe(True)
def allow_request(merchant_id):
    key = f"rate:{merchant_id}:{int(time.time())}"
    n, _ = r.pipeline().incr(key).expire(key, 2).execute()
    return n <= config.RATE_LIMIT


@_safe(False)
def breaker_open(provider):
    return bool(r.exists(f"breaker:{provider}:open"))


@_safe(None)
def breaker_record(provider, ok):
    fails, opened = f"breaker:{provider}:fails", f"breaker:{provider}:open"
    if ok:
        r.delete(fails, opened)
        return
    n, _ = r.pipeline().incr(fails).expire(fails, config.BREAKER_WINDOW).execute()
    if n >= config.BREAKER_THRESHOLD:
        # The failure count outlives the open window, so after it closes a single failure reopens it.
        r.set(opened, 1, ex=config.BREAKER_OPEN)

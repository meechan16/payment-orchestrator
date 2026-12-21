"""Talks to payment providers and sorts every reply into one of four outcomes.

succeeded / declined   the provider gave a final answer
failed                 the request definitely took no money, so trying elsewhere is safe
unknown                it may have taken money (timeout, dropped connection, 5xx)
"""
import logging
import time
from dataclasses import dataclass

import httpx

from . import cache, config
from .observability import PROVIDER_CALLS, PROVIDER_LATENCY

log = logging.getLogger("providers")

client = httpx.Client(timeout=config.PROVIDER_TIMEOUT)


@dataclass
class Result:
    outcome: str
    ref: str | None = None
    error: str | None = None


def _send(provider, path, key, body):
    try:
        res = client.post(config.PROVIDERS[provider] + path, json=body, headers={"Idempotency-Key": key})
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
        return Result("failed", error=f"unreachable: {type(e).__name__}")
    except httpx.TransportError as e:
        return Result("unknown", error=type(e).__name__)
    try:
        data = res.json()
        if res.status_code == 200 and data["status"] == "succeeded":
            return Result("succeeded", ref=data["id"])
        if res.status_code == 402:
            return Result("declined", error=data["code"])
        if res.status_code == 503 and data.get("code") == "not_processed":
            return Result("failed", error="not_processed")
    except (ValueError, KeyError, AttributeError, TypeError):
        pass
    if 400 <= res.status_code < 500 and res.status_code not in (408, 409, 425, 429):
        return Result("failed", error=f"rejected: HTTP {res.status_code}")
    return Result("unknown", error=f"HTTP {res.status_code}")


def _tracked(provider, path, key, body):
    operation = path.strip("/")
    start = time.perf_counter()
    result = _send(provider, path, key, body)
    PROVIDER_LATENCY.labels(provider, operation).observe(time.perf_counter() - start)
    PROVIDER_CALLS.labels(provider, operation, result.outcome).inc()
    log.info("%s %s: %s", provider, operation, result.outcome,
             extra={"provider": provider, "operation": operation, "outcome": result.outcome, "key": key,
                    "error": result.error})
    cache.breaker_record(provider, ok=result.outcome in ("succeeded", "declined"))
    return result


def charge(provider, key, amount, currency, payment_method):
    return _tracked(provider, "/charges", key,
                    {"amount": amount, "currency": currency, "payment_method": payment_method})


def refund(provider, key, charge_ref, amount):
    return _tracked(provider, "/refunds", key, {"charge": charge_ref, "amount": amount})


def choose(failures):
    """Pick the healthy provider that has failed this payment least; ties go to the configured order."""
    healthy = [p for p in config.PROVIDERS if not cache.breaker_open(p)]
    return min(healthy, key=lambda p: failures.get(p, 0), default=None)

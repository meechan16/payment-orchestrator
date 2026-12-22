"""The HTTP API. It only writes intent to Postgres and returns; workers do the slow parts."""
import hashlib
import json
import logging
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from psycopg import OperationalError
from psycopg.types.json import Json
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field

from . import admin, cache, config, db, merchants
from .db import new_id, tx
from .observability import HTTP_LATENCY, HTTP_REQUESTS, QueueCollector, log_context, setup_logging
from .states import IllegalTransition, enqueue, lock, record, transition, view

setup_logging()
log = logging.getLogger("api")
_queue_collector = QueueCollector()


@asynccontextmanager
async def lifespan(_):
    config.validate()
    db.pool.open(wait=True, timeout=60)
    db.check_schema()
    REGISTRY.register(_queue_collector)
    if config.DEMO_MODE:
        from . import demo
        demo.seed()
    else:  # the demo merchant's key is public, so it must not work outside demo mode
        db.disable_merchant(config.DEMO_MERCHANT)
    stop, threads = threading.Event(), []
    if config.EMBEDDED_WORKER:
        from . import worker
        threads = worker.start(stop)
    log.info("api ready", extra={"demo_mode": config.DEMO_MODE, "app_env": config.APP_ENV,
                                 "embedded_worker": config.EMBEDDED_WORKER, "embedded_mocks": config.EMBEDDED_MOCKS})
    yield
    stop.set()
    for t in threads:
        if not t.daemon:
            t.join(timeout=config.JOB_LEASE)  # let each finish its current job
    REGISTRY.unregister(_queue_collector)
    db.pool.close()


app = FastAPI(title="Payment orchestrator", version="1.0", lifespan=lifespan)


@app.middleware("http")
async def observe(request: Request, call_next):
    """Give every request an id, log one line for it, and count it. The id goes back in X-Request-Id."""
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if 0 < len(incoming) <= 64 and incoming.isprintable() else f"req_{secrets.token_hex(8)}"
    token = log_context.set({"request_id": request_id})
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-Id"] = request_id
        return response
    finally:
        elapsed = time.perf_counter() - start
        route = getattr(request.scope.get("route"), "path", "unmatched")  # the template, so ids don't explode labels
        HTTP_REQUESTS.labels(request.method, route, str(status)).inc()
        HTTP_LATENCY.labels(request.method, route).observe(elapsed)
        if route not in ("/metrics", "/livez", "/readyz", "/health"):
            ids = {k: v for k, v in request.scope.get("path_params", {}).items() if k.endswith("_id")}
            log.info("%s %s %s", request.method, route, status,
                     extra={"status": status, "duration_ms": round(elapsed * 1000, 1),
                            "merchant_id": getattr(request.state, "merchant_id", None), **ids})
        log_context.reset(token)


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
}


class LimitBody:
    """Stop reading a request body past MAX_BODY_BYTES, whether or not it declared its length.

    Past the limit the app is told the client went away, whatever it sends is dropped, and the client gets a 413.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        seen, over, started = 0, False, False

        async def limited():
            nonlocal seen, over
            if over:
                return {"type": "http.disconnect"}
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > config.MAX_BODY_BYTES:
                over = True
                return {"type": "http.disconnect"}
            return message

        async def guarded(message):
            nonlocal started
            if not over:
                started = True
                await send(message)

        try:
            await self.app(scope, limited, guarded)
        except Exception:
            if not over:
                raise
        if over and not started:
            await _error(413, "too_large", f"Request bodies are limited to {config.MAX_BODY_BYTES} bytes")(
                scope, receive, send)


@app.middleware("http")
async def harden(request: Request, call_next):
    """Refuse bodies that say they are too big before reading them, and send safe headers on every response."""
    length = request.headers.get("content-length", "")
    if length and (not length.isdigit() or int(length) > config.MAX_BODY_BYTES):
        return _error(413, "too_large", f"Request bodies are limited to {config.MAX_BODY_BYTES} bytes")
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    if request.url.path.startswith(("/v1/", "/admin")):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/assets/"):  # fonts never change; the stylesheet must match the page it came with
        response.headers["Cache-Control"] = "max-age=31536000" if request.url.path.endswith(".woff2") else "no-cache"
    if config.APP_ENV == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


class ApiError(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message


def _error(status, code, message):
    return JSONResponse({"error": {"code": code, "message": message}}, status)


app.add_exception_handler(ApiError, lambda _, e: _error(e.status, e.code, e.message))
app.add_exception_handler(admin.AdminError, lambda _, e: _error(e.status, e.code, e.message))
app.add_exception_handler(IllegalTransition, lambda _, e: _error(409, "invalid_state", f"Not allowed: {e}"))
for _exc in (OperationalError, PoolTimeout):
    app.add_exception_handler(_exc, lambda _, e: _error(503, "unavailable", "Try again with the same Idempotency-Key"))


@app.exception_handler(RequestValidationError)
async def _invalid(_, e):
    err = e.errors()[0]
    return _error(422, "invalid_request", f"{'.'.join(map(str, err['loc'][1:]))}: {err['msg']}")


def merchant(request: Request, authorization: Annotated[str, Header()] = ""):
    key = authorization.removeprefix("Bearer ")
    m = merchants.authenticate(key)
    if not m:
        raise ApiError(401, "unauthorized", "Unknown API key")
    request.state.merchant_id = m["id"]  # for the access log line
    if not cache.allow_request(m["id"]):
        raise ApiError(429, "rate_limited", "Too many requests; slow down and retry")
    return m


Merchant = Annotated[dict, Depends(merchant)]
IdemKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)]


class NewPayment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: int = Field(gt=0, le=10**12, strict=True, description="Minor units: 49900 is 499.00")
    currency: Literal["INR", "USD", "EUR", "GBP"]
    payment_method: str = Field(min_length=1, max_length=100, description="A provider token, never a card number")
    description: str | None = Field(None, max_length=500)


class NewRefund(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: int | None = Field(None, gt=0, strict=True, description="Leave out to refund everything left")


def idempotent(m, key, request: Request, body: BaseModel, work):
    """Run work(conn) once per key. The key, the work and the response commit in one transaction.

    A simultaneous duplicate blocks on the primary key until the first commits, then replays its response.
    """
    digest = hashlib.sha256(json.dumps([request.method, request.url.path, body.model_dump()]).encode()).hexdigest()
    with tx() as c:
        fresh = c.execute("""INSERT INTO idempotency_keys (merchant_id, key, request_hash) VALUES (%s,%s,%s)
                             ON CONFLICT DO NOTHING""", (m["id"], key, digest)).rowcount
        if fresh:
            status, response = work(c)
            c.execute("UPDATE idempotency_keys SET status_code=%s, response=%s WHERE merchant_id=%s AND key=%s",
                      (status, Json(response), m["id"], key))
            return JSONResponse(response, status)
        saved = c.execute("SELECT * FROM idempotency_keys WHERE merchant_id=%s AND key=%s", (m["id"], key)).fetchone()
    if saved["request_hash"] != digest:
        raise ApiError(422, "idempotency_mismatch", "This Idempotency-Key was used for a different request")
    return JSONResponse(saved["response"], saved["status_code"], headers={"Idempotent-Replayed": "true"})


def owned(c, m, payment_id, for_update=False):
    p = lock(c, payment_id) if for_update else \
        c.execute("SELECT * FROM payments WHERE id=%s", (payment_id,)).fetchone()
    if not p or p["merchant_id"] != m["id"]:
        raise ApiError(404, "not_found", "No such payment")
    return p


@app.post("/v1/payments", status_code=202)
def create_payment(body: NewPayment, m: Merchant, key: IdemKey, request: Request):
    def work(c):
        p = c.execute("""INSERT INTO payments (id, merchant_id, amount, currency, payment_method, description)
                         VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
                      (new_id("pay"), m["id"], body.amount, body.currency, body.payment_method,
                       body.description)).fetchone()
        record(c, p["id"], "payment.created")
        enqueue(c, "payment", p["id"])
        return 202, view(p)
    return idempotent(m, key, request, body, work)


@app.get("/v1/payments")
def list_payments(m: Merchant, limit: int = 20, before: str | None = None):
    with tx() as c:
        rows = c.execute("""SELECT * FROM payments WHERE merchant_id=%(m)s AND (%(b)s::text IS NULL OR
                              (created_at, id) < (SELECT created_at, id FROM payments WHERE id=%(b)s AND merchant_id=%(m)s))
                            ORDER BY created_at DESC, id DESC LIMIT %(n)s""",
                         {"m": m["id"], "b": before, "n": max(1, min(limit, 100))}).fetchall()
    return {"data": [view(p) for p in rows]}


@app.get("/v1/payments/{payment_id}")
def get_payment(payment_id: str, m: Merchant):
    cached = cache.get_payment(payment_id)
    if cached and cached["merchant_id"] == m["id"]:
        return JSONResponse(cached, headers={"X-Cache": "hit"})
    with tx() as c:
        body = view(owned(c, m, payment_id))
    cache.put_payment(body)
    return JSONResponse(body, headers={"X-Cache": "miss"})


@app.get("/v1/payments/{payment_id}/events")
def get_events(payment_id: str, m: Merchant):
    with tx() as c:
        owned(c, m, payment_id)
        rows = c.execute("SELECT id, type, data, created_at FROM events WHERE payment_id=%s ORDER BY seq",
                         (payment_id,)).fetchall()
    return {"data": rows}


@app.post("/v1/payments/{payment_id}/cancel")
def cancel_payment(payment_id: str, m: Merchant):
    """Only possible before the first attempt. After that, money may have moved: refund instead."""
    with tx() as c:
        p = owned(c, m, payment_id, for_update=True)
        if p["status"] != "canceled":
            p = transition(c, p, "canceled")
    cache.put_payment(view(p))
    return view(p)


@app.post("/v1/payments/{payment_id}/refunds", status_code=202)
def create_refund(payment_id: str, body: NewRefund, m: Merchant, key: IdemKey, request: Request):
    def work(c):
        p = owned(c, m, payment_id, for_update=True)  # the lock makes simultaneous refunds take turns
        if p["status"] not in ("succeeded", "partially_refunded"):
            raise ApiError(409, "not_refundable", f"A {p['status']} payment cannot be refunded")
        held = c.execute("SELECT coalesce(sum(amount),0)::bigint s FROM refunds WHERE payment_id=%s AND status<>'failed'",
                         (payment_id,)).fetchone()["s"]
        left = p["amount"] - held
        amount = body.amount or left
        if left == 0 or amount > left:
            raise ApiError(409, "refund_too_large", f"Only {left} is left to refund")
        r = c.execute("INSERT INTO refunds (id, payment_id, amount) VALUES (%s,%s,%s) RETURNING *",
                      (new_id("ref"), payment_id, amount)).fetchone()
        record(c, payment_id, "refund.created", refund=r["id"], amount=amount)
        enqueue(c, "refund", r["id"])
        return 202, {"id": r["id"], "payment_id": payment_id, "amount": amount, "status": "pending"}
    return idempotent(m, key, request, body, work)


@app.get("/v1/refunds/{refund_id}")
def get_refund(refund_id: str, m: Merchant):
    with tx() as c:
        r = c.execute("""SELECT r.id, r.payment_id, r.amount, r.status, r.error FROM refunds r
                         JOIN payments p ON p.id=r.payment_id WHERE r.id=%s AND p.merchant_id=%s""",
                      (refund_id, m["id"])).fetchone()
    if not r:
        raise ApiError(404, "not_found", "No such refund")
    return r


@app.get("/v1/webhook-deliveries")
def list_deliveries(m: Merchant, status: Literal["pending", "delivered", "dead"] | None = None):
    with tx() as c:
        rows = c.execute("""SELECT id, event_id, status, attempts, last_error, created_at, delivered_at
                            FROM webhook_deliveries WHERE merchant_id=%s AND (%s::text IS NULL OR status=%s)
                            ORDER BY created_at DESC LIMIT 100""", (m["id"], status, status)).fetchall()
    return {"data": rows}


@app.post("/v1/webhook-deliveries/{delivery_id}/redeliver", status_code=202)
def redeliver(delivery_id: str, m: Merchant):
    with tx() as c:
        n = c.execute("""UPDATE webhook_deliveries SET status='pending', attempts=0
                         WHERE id=%s AND merchant_id=%s AND status<>'pending'""", (delivery_id, m["id"])).rowcount
        if not n:
            raise ApiError(409, "not_redeliverable", "Unknown delivery, or it is still being sent")
        enqueue(c, "webhook", delivery_id)
    return {"id": delivery_id, "status": "pending"}


class WebhookEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str | None = Field(max_length=2000, description="https URL on the public internet, or null to stop webhooks")


@app.put("/v1/webhook-endpoint")
def set_webhook_endpoint(body: WebhookEndpoint, m: Merchant):
    """Where this merchant's webhooks go. Private and internal addresses are refused (SSRF)."""
    if config.DEMO_MODE and m["id"] == config.DEMO_MERCHANT:
        raise ApiError(403, "forbidden", "The demo merchant's key is public, so its webhook URL is fixed")
    if body.url:
        try:
            merchants.check_webhook_url(body.url)
        except merchants.UnsafeWebhookUrl as e:
            raise ApiError(422, "unsafe_webhook_url", str(e)) from e
    with tx() as c:
        c.execute("UPDATE merchants SET webhook_url=%s WHERE id=%s", (body.url, m["id"]))
    return {"url": body.url}


@app.get("/livez", include_in_schema=False)
def livez():
    """The process is up. Restart it if this fails; it checks nothing else on purpose."""
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
@app.get("/health", include_in_schema=False)
def readyz():
    """Ready for traffic: Postgres answers. Redis is reported but optional, because everything falls back without it."""
    try:
        with tx() as c:
            c.execute("SELECT 1")
    except (OperationalError, PoolTimeout):
        return JSONResponse({"status": "unavailable", "postgres": "down"}, 503)
    redis = "off" if cache.r is None else "up" if cache.ping() else "degraded"
    return {"status": "ok", "postgres": "up", "redis": redis}


@app.get("/metrics", include_in_schema=False)
def metrics(authorization: Annotated[str, Header()] = ""):
    if config.METRICS_TOKEN and not secrets.compare_digest(authorization, f"Bearer {config.METRICS_TOKEN}"):
        raise ApiError(401, "unauthorized", "Metrics need the METRICS_TOKEN")
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


app.include_router(admin.router)
app.include_router(admin.page)
app.mount("/assets", StaticFiles(directory=Path(__file__).parent / "static" / "assets"), name="assets")
app.add_middleware(LimitBody)

if config.DEMO_MODE:
    from .demo import router
    app.include_router(router)

if config.EMBEDDED_MOCKS:  # the pretend providers and merchant shop, at MOCKS_URL = http://127.0.0.1:$PORT/_mocks
    from mocks.server import app as mocks_app
    app.mount("/_mocks", mocks_app)

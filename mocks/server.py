"""Stand-ins for the outside world: payment providers you can break, and a merchant's webhook endpoint.

Provider modes:
  healthy   answers quickly
  down      refuses before doing anything (503 not_processed)
  hang      never processes the charge and never answers
  lost      takes the money, then the reply gets lost  <- the case that causes double charges
  flaky     a random mix of all of the above
"""
import asyncio
import os
import random
import secrets
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.webhooks import verify

app = FastAPI()
HANG = float(os.getenv("MOCK_HANG", 4))
SECRET = os.getenv("DEMO_WEBHOOK_SECRET", "whsec_demo")
MODES = ("healthy", "down", "hang", "lost", "flaky")
names = os.getenv("PROVIDERS", "atlas,birch").split(",")
mode = dict.fromkeys(names, "healthy")
book: dict[str, dict[str, Any]] = {n: {} for n in names}  # provider -> idempotency key -> saved reply
shop: dict[str, Any] = {"mode": "healthy", "seen": {}, "received": 0, "bad_signatures": 0}


def _once(provider, key, make):
    """A real provider's idempotency: the same key always returns the first answer."""
    if key not in book[provider]:
        book[provider][key] = make()
    status, body = book[provider][key]
    return JSONResponse(body, status)


async def _respond(provider, key, make):
    m = mode[provider]
    if m == "flaky":
        m = random.choice(["healthy", "healthy", "down", "hang", "lost"])
    if m == "down":
        return JSONResponse({"code": "not_processed"}, 503)
    if m == "hang":
        await asyncio.sleep(HANG)
        return JSONResponse({"code": "timeout"}, 504)
    reply = _once(provider, key, make)
    if m == "lost":
        await asyncio.sleep(HANG)
    else:
        await asyncio.sleep(random.uniform(0.02, 0.08))
    return reply


@app.post("/{provider}/charges")
async def charge(provider: str, request: Request, idempotency_key: str = Header()):
    b = await request.json()

    def make():
        if b["payment_method"] == "pm_declined":
            return 402, {"status": "declined", "code": "insufficient_funds"}
        return 200, {"status": "succeeded", "id": "ch_" + secrets.token_hex(8), "amount": b["amount"]}
    return await _respond(provider, idempotency_key, make)


@app.post("/{provider}/refunds")
async def refund(provider: str, request: Request, idempotency_key: str = Header()):
    b = await request.json()
    return await _respond(provider, idempotency_key, lambda: (
        200, {"status": "succeeded", "id": "re_" + secrets.token_hex(8), "amount": b["amount"]}))


@app.post("/shop")
async def webhook(request: Request, webhook_signature: str = Header("")):
    body = (await request.body()).decode()
    if not verify(SECRET, webhook_signature, body):
        shop["bad_signatures"] += 1
        return JSONResponse({}, 400)
    if shop["mode"] == "down" or (shop["mode"] == "flaky" and random.random() < 0.4):
        return JSONResponse({}, 500)
    event = (await request.json())["id"]
    shop["received"] += 1
    shop["seen"][event] = shop["seen"].get(event, 0) + 1
    if shop["mode"] == "flaky" and random.random() < 0.3:
        return JSONResponse({}, 500)      # handled it, but the sender thinks it failed
    return {}


@app.get("/_control")
def state():
    return {"modes": mode, "shop": shop["mode"], "received": shop["received"], "unique": len(shop["seen"]),
            "bad_signatures": shop["bad_signatures"]}


@app.get("/_control/charges")
def charges():
    """Money actually taken, as the providers see it: the independent check on the orchestrator."""
    return {n: {k: b["id"] for k, (s, b) in book[n].items() if s == 200} for n in names}


@app.put("/_control/{target}/{new_mode}")
def control(target: str, new_mode: str):
    if new_mode not in MODES or target not in (*names, "shop"):
        return JSONResponse({"error": "unknown target or mode"}, 400)
    if target == "shop":
        shop["mode"] = new_mode
    else:
        mode[target] = new_mode
    return state()

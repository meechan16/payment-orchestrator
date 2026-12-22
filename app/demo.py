"""Dashboard and fault switches. Loaded only when DEMO_MODE=true; never enable it in production."""
from collections import Counter
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter
from fastapi.responses import FileResponse

from . import cache, config, db

router = APIRouter(include_in_schema=False)
API_KEY = config.DEMO_API_KEY
http = httpx.Client(base_url=config.MOCKS_URL, timeout=3)


def seed():
    """Create the demo merchant, or bring it back with the current key and secret."""
    db.create_merchant(config.DEMO_MERCHANT, "Demo shop", API_KEY, f"{config.MOCKS_URL}/shop", config.DEMO_WEBHOOK_SECRET)


def audit():
    """Compare what providers say they took against what we recorded."""
    charges = http.get("/_control/charges").raise_for_status().json()
    taken = {attempt for by_key in charges.values() for attempt in by_key}
    with db.tx() as c:
        owner = {r["id"]: r["payment_id"] for r in c.execute(
            "SELECT id, payment_id FROM attempts WHERE id = ANY(%s)", (list(taken),))}
        ok = {r["id"] for r in c.execute("SELECT id FROM attempts WHERE status='succeeded'")}
        ledger = c.execute("SELECT coalesce(sum(amount),0)::bigint s FROM ledger_entries").fetchone()["s"]
    per_payment = Counter(owner.values())
    return {"charged_twice": sum(n > 1 for n in per_payment.values()),
            "taken_not_recorded": len(set(owner) - ok), "ledger_sum": ledger}


@router.api_route("/", methods=["GET", "HEAD"])
def dashboard():
    return FileResponse(Path(__file__).parent / "static" / "dashboard.html")


@router.get("/demo/state")
def state(status: Literal["succeeded", "processing", "requires_review", "failed"] | None = None):
    wanted = ["created", "processing"] if status == "processing" else [status] if status else None
    with db.tx() as c:
        payments = c.execute("""
            SELECT p.id, p.amount, p.currency, p.status, p.provider, p.failure_code, p.created_at,
                   coalesce(json_agg(json_build_object('provider', a.provider, 'status', a.status, 'sends', a.sends)
                            ORDER BY a.seq) FILTER (WHERE a.id IS NOT NULL), '[]') attempts
            FROM (SELECT * FROM payments WHERE merchant_id=%s AND (%s::text[] IS NULL OR status = ANY(%s))
                  ORDER BY created_at DESC LIMIT 40) p
            LEFT JOIN attempts a ON a.payment_id=p.id
            GROUP BY p.id, p.amount, p.currency, p.status, p.provider, p.failure_code, p.created_at
            ORDER BY p.created_at DESC""", (config.DEMO_MERCHANT, wanted, wanted)).fetchall()
        counts = {r["status"]: r["n"] for r in c.execute("SELECT status, count(*) n FROM payments GROUP BY 1")}
        hooks = {r["status"]: r["n"] for r in c.execute("SELECT status, count(*) n FROM webhook_deliveries GROUP BY 1")}
        retries = c.execute("SELECT coalesce(sum(sends),0)::bigint - count(DISTINCT payment_id) n FROM attempts").fetchone()["n"]
        volume = {r["provider"]: r["s"] for r in c.execute("""
            SELECT provider, sum(amount - refunded_amount)::bigint s FROM payments
            WHERE currency='INR' AND status IN ('succeeded', 'partially_refunded', 'refunded') GROUP BY 1""")}
    mock = http.get("/_control").json()
    return {"api_key": API_KEY, "payments": payments, "counts": counts, "webhooks": hooks, "retries": retries,
            "volume": volume,
            "providers": [{"name": n, "mode": mock["modes"].get(n), "open": cache.breaker_open(n)} for n in config.PROVIDERS],
            "shop": mock["shop"], "audit": audit()}


@router.put("/demo/control/{target}/{mode}")
def control(target: str, mode: str):
    return http.put(f"/_control/{target}/{mode}").json()

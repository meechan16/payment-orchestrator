"""Operator API: merchants, API keys, and settling payments stuck in review.

Off unless ADMIN_TOKEN is set. Every call needs "Authorization: Bearer <ADMIN_TOKEN>".
"""
import secrets
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from . import config, merchants, processor
from .db import tx
from .jobs import enqueue
from .states import view


class AdminError(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message


def require_admin(authorization: Annotated[str, Header()] = ""):
    if not config.ADMIN_TOKEN:
        raise AdminError(404, "not_found", "The admin API is off; set ADMIN_TOKEN to turn it on")
    if not secrets.compare_digest(authorization.encode(), f"Bearer {config.ADMIN_TOKEN}".encode()):
        raise AdminError(401, "unauthorized", "Wrong admin token")


router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])
page = APIRouter(include_in_schema=False)


@page.get("/admin")
def admin_page():
    """The review screen. It is static; every action it takes goes through the token-protected API below."""
    return FileResponse(Path(__file__).parent / "static" / "admin.html")


class NewMerchant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    webhook_url: str | None = Field(None, max_length=2000)


def _merchant_out(c, m):
    keys = c.execute("""SELECT id, prefix, created_at, last_used_at, revoked_at FROM api_keys
                        WHERE merchant_id=%s ORDER BY created_at""", (m["id"],)).fetchall()
    return {"id": m["id"], "name": m["name"], "webhook_url": m["webhook_url"], "disabled_at": m["disabled_at"],
            "api_keys": keys}


@router.post("/merchants", status_code=201)
def create_merchant(body: NewMerchant):
    try:
        m, api_key, secret = merchants.create(body.name, body.webhook_url)
    except merchants.UnsafeWebhookUrl as e:
        raise AdminError(422, "unsafe_webhook_url", str(e)) from e
    with tx() as c:
        out = _merchant_out(c, m)
    return {**out, "api_key": api_key, "webhook_secret": secret,
            "note": "Store api_key and webhook_secret now: they are not shown again"}


@router.get("/merchants")
def list_merchants():
    with tx() as c:
        return {"data": [_merchant_out(c, m) for m in c.execute("SELECT * FROM merchants ORDER BY id").fetchall()]}


def _get_merchant(c, merchant_id):
    m = c.execute("SELECT * FROM merchants WHERE id=%s", (merchant_id,)).fetchone()
    if not m:
        raise AdminError(404, "not_found", "No such merchant")
    return m


@router.post("/merchants/{merchant_id}/disable")
def disable_merchant(merchant_id: str):
    with tx() as c:
        _get_merchant(c, merchant_id)
        m = c.execute("UPDATE merchants SET disabled_at=coalesce(disabled_at, now()) WHERE id=%s RETURNING *",
                      (merchant_id,)).fetchone()
        return _merchant_out(c, m)


@router.post("/merchants/{merchant_id}/enable")
def enable_merchant(merchant_id: str):
    with tx() as c:
        _get_merchant(c, merchant_id)
        m = c.execute("UPDATE merchants SET disabled_at=NULL WHERE id=%s RETURNING *", (merchant_id,)).fetchone()
        return _merchant_out(c, m)


@router.post("/merchants/{merchant_id}/api-keys", status_code=201)
def create_key(merchant_id: str):
    """Rotation: create a new key, move the merchant onto it, then revoke the old one."""
    with tx() as c:
        _get_merchant(c, merchant_id)
        row, api_key = merchants.add_key(c, merchant_id)
    return {**row, "api_key": api_key, "note": "Store api_key now: it is not shown again"}


@router.post("/api-keys/{key_id}/revoke")
def revoke_key(key_id: str):
    row = merchants.revoke_key(key_id)
    if not row:
        raise AdminError(404, "not_found", "No such API key")
    return row


# ---- payments waiting for a person ---------------------------------------------------------------

@router.get("/payments")
def list_payments(status: Literal["requires_review", "processing", "created", "failed", "succeeded"] = "requires_review",
                  limit: int = 50):
    with tx() as c:
        rows = c.execute("""SELECT p.*, (SELECT json_agg(json_build_object('id', a.id, 'provider', a.provider,
                                   'status', a.status, 'sends', a.sends, 'provider_ref', a.provider_ref,
                                   'error', a.error) ORDER BY a.seq) FROM attempts a WHERE a.payment_id = p.id) attempts
                            FROM payments p WHERE status=%s ORDER BY created_at LIMIT %s""",
                         (status, max(1, min(limit, 200)))).fetchall()
    return {"data": [{**view(p), "attempts": p["attempts"] or []} for p in rows]}


@router.get("/payments/{payment_id}/events")
def payment_events(payment_id: str):
    with tx() as c:
        return {"data": c.execute("SELECT id, type, data, created_at FROM events WHERE payment_id=%s ORDER BY seq",
                                  (payment_id,)).fetchall()}


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["succeeded", "failed"]
    note: str = Field(min_length=3, max_length=1000, description="What you checked, e.g. the provider dashboard")
    provider_ref: str | None = Field(None, max_length=200, description="The provider's charge id, if it succeeded")


@router.post("/payments/{payment_id}/resolve")
def resolve(payment_id: str, body: Resolution):
    try:
        return view(processor.resolve_by_hand(payment_id, body.outcome, body.note, body.provider_ref))
    except processor.CannotResolve as e:
        raise AdminError(409, "cannot_resolve", str(e)) from e


@router.post("/payments/{payment_id}/recheck", status_code=202)
def recheck(payment_id: str):
    """Ask the provider again right away instead of waiting for the next backoff."""
    with tx() as c:
        p = c.execute("SELECT status FROM payments WHERE id=%s", (payment_id,)).fetchone()
        if not p or p["status"] != "requires_review":
            raise AdminError(409, "cannot_recheck", "Only payments in requires_review can be rechecked")
        if not c.execute("UPDATE jobs SET run_at=now() WHERE kind='payment' AND ref=%s AND NOT done",
                         (payment_id,)).rowcount:
            enqueue(c, "payment", payment_id)
    return {"id": payment_id, "status": "requires_review", "recheck": "queued"}

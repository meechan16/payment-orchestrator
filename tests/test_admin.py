"""Operator API, API keys, settling stuck payments, webhook URL checks and request hardening."""
import re
import time

import httpx
import pytest

from app import config, db, merchants, worker
from mocks import server as mocks

ADMIN = {"Authorization": "Bearer " + "a" * 40}


@pytest.fixture
def admin(client, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_TOKEN", "a" * 40)

    def call(method, path, **kw):
        return client.request(method, path, headers=ADMIN, **kw)
    return call


def as_merchant(client, key):
    client.headers["Authorization"] = f"Bearer {key}"


def test_admin_api_is_off_without_a_token(client):
    assert client.get("/admin/merchants", headers=ADMIN).status_code == 404


def test_admin_api_needs_the_right_token(admin, client):
    assert client.get("/admin/merchants", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert admin("GET", "/admin/merchants").status_code == 200


def test_key_rotation_and_revocation(admin, client, pay):
    made = admin("POST", "/admin/merchants", json={"name": "Acme"}).json()
    first = made["api_key"]
    assert first.startswith("sk_") and len(first) > 40 and made["webhook_secret"].startswith("whsec_")
    as_merchant(client, first)
    assert pay().status_code == 202

    second = admin("POST", f"/admin/merchants/{made['id']}/api-keys").json()
    assert second["prefix"] == second["api_key"][:12]
    assert admin("POST", f"/admin/api-keys/{made['api_keys'][0]['id']}/revoke").status_code == 200
    assert pay().status_code == 401  # the old key is dead
    as_merchant(client, second["api_key"])
    assert pay().status_code == 202  # the new one works, with no gap

    with db.tx() as c:
        stored = c.execute("SELECT * FROM api_keys WHERE merchant_id=%s", (made["id"],)).fetchall()
    assert all(first not in str(row.values()) for row in stored)  # only hashes are kept
    listed = next(m for m in admin("GET", "/admin/merchants").json()["data"] if m["id"] == made["id"])
    assert [k["revoked_at"] is not None for k in listed["api_keys"]] == [True, False]
    assert listed["api_keys"][1]["last_used_at"] is not None

    admin("POST", f"/admin/merchants/{made['id']}/disable")
    assert pay().status_code == 401
    admin("POST", f"/admin/merchants/{made['id']}/enable")
    assert pay().status_code == 202


def stuck_payment(client, pay):
    mocks.mode["atlas"] = "hang"
    pid = pay().json()["id"]
    end = time.time() + 6
    while client.get(f"/v1/payments/{pid}").json()["status"] != "requires_review" and time.time() < end:
        if not worker.run_one():
            time.sleep(0.01)
    assert client.get(f"/v1/payments/{pid}").json()["status"] == "requires_review"
    return pid


def test_settle_a_stuck_payment_as_succeeded(admin, client, pay, drain):
    pid = stuck_payment(client, pay)
    listed = admin("GET", "/admin/payments").json()["data"]
    assert [p["id"] for p in listed] == [pid] and listed[0]["attempts"][0]["status"] == "unknown"

    assert admin("POST", f"/admin/payments/{pid}/resolve", json={"outcome": "succeeded"}).status_code == 422  # note
    r = admin("POST", f"/admin/payments/{pid}/resolve",
              json={"outcome": "succeeded", "note": "atlas dashboard shows it captured", "provider_ref": "ch_x"})
    assert r.status_code == 200 and r.json()["status"] == "succeeded"

    mocks.mode["atlas"] = "healthy"
    with db.tx() as c:
        before = c.execute("SELECT sends FROM attempts WHERE payment_id=%s", (pid,)).fetchone()["sends"]
    drain()
    with db.tx() as c:
        a = c.execute("SELECT * FROM attempts WHERE payment_id=%s", (pid,)).fetchone()
        ledger = c.execute("SELECT sum(amount) s, count(*) n FROM ledger_entries WHERE txn=%s", (a["id"],)).fetchone()
    assert a["sends"] == before and a["status"] == "succeeded" and a["provider_ref"] == "ch_x"  # nobody asked again
    assert (ledger["n"], ledger["s"]) == (2, 0)
    types = [e["type"] for e in admin("GET", f"/admin/payments/{pid}/events").json()["data"]]
    assert "attempt.resolved_by_hand" in types and types[-1] == "payment.succeeded"
    assert admin("POST", f"/admin/payments/{pid}/resolve",
                 json={"outcome": "failed", "note": "changed my mind"}).status_code == 409


def test_settle_a_stuck_payment_as_failed_and_recheck(admin, client, pay):
    pid = stuck_payment(client, pay)
    assert admin("POST", f"/admin/payments/{pid}/recheck").status_code == 202
    r = admin("POST", f"/admin/payments/{pid}/resolve", json={"outcome": "failed", "note": "no charge at atlas"})
    assert r.json()["status"] == "failed" and r.json()["failure_code"] == "settled_by_hand"
    assert admin("POST", f"/admin/payments/{pid}/recheck").status_code == 409


def test_admin_page_is_served(client):
    r = client.get("/admin")
    assert r.status_code == 200 and "then record the result" in r.text and r.headers["X-Frame-Options"] == "DENY"


# ---- webhook URLs --------------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "https://127.0.0.1/hook", "https://10.0.0.5/hook", "https://169.254.169.254/latest/meta-data",
    "https://[::1]/hook", "https://[::ffff:192.168.1.1]/hook", "https://localhost/hook",
    "http://8.8.8.8/hook", "https://user:pw@8.8.8.8/hook", "ftp://8.8.8.8/x", "/relative",
])
def test_private_webhook_urls_are_refused(monkeypatch, url):
    monkeypatch.setattr(config, "ALLOW_PRIVATE_WEBHOOKS", False)
    with pytest.raises(merchants.UnsafeWebhookUrl):
        merchants.check_webhook_url(url)


def test_public_and_mock_shop_urls_are_allowed(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_PRIVATE_WEBHOOKS", False)
    merchants.check_webhook_url("https://8.8.8.8/hooks")
    merchants.check_webhook_url(config.MOCKS_URL + "/shop")


def test_merchant_sets_its_webhook_url(client, monkeypatch):
    monkeypatch.setattr(config, "ALLOW_PRIVATE_WEBHOOKS", False)
    r = client.put("/v1/webhook-endpoint", json={"url": "https://169.254.169.254/x"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsafe_webhook_url"
    assert client.put("/v1/webhook-endpoint", json={"url": "https://8.8.8.8/hooks"}).json() == {"url": "https://8.8.8.8/hooks"}


def test_demo_merchant_cannot_move_its_webhook(client, monkeypatch):
    monkeypatch.setattr(config, "DEMO_MODE", True)
    monkeypatch.setattr(config, "DEMO_MERCHANT", "m1")
    assert client.put("/v1/webhook-endpoint", json={"url": "https://8.8.8.8/x"}).status_code == 403


def test_delivery_rechecks_the_url(client, pay, drain, monkeypatch):
    with db.tx() as c:
        c.execute("UPDATE merchants SET webhook_url='https://127.0.0.1:1/x' WHERE id='m1'")
    monkeypatch.setattr(config, "ALLOW_PRIVATE_WEBHOOKS", False)
    pay()
    drain()
    errors = {d["last_error"] for d in client.get("/v1/webhook-deliveries").json()["data"]}
    assert errors and all(e.startswith("unsafe URL") for e in errors)


# ---- request hardening ---------------------------------------------------------------------------

def test_security_headers(client):
    r = client.get("/v1/payments")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["Cache-Control"] == "no-store"


def test_oversized_bodies_are_refused(client, monkeypatch):
    monkeypatch.setattr(config, "MAX_BODY_BYTES", 100)
    big = {"amount": 5000, "currency": "INR", "payment_method": "pm_card", "description": "x" * 400}
    r = client.post("/v1/payments", json=big, headers={"Idempotency-Key": "big"})
    assert r.status_code == 413

    def chunks():
        yield b'{"amount": 5000, "currency": "INR", "payment_method": "pm_card", "description": "'
        yield b"x" * 400 + b'"}'
    r = client.post("/v1/payments", content=chunks(), headers={"Idempotency-Key": "big2", "Content-Type": "application/json"})
    assert r.status_code == 413


def test_review_screen_loads_only_our_own_assets(client):
    """The page's CSP allows nothing from elsewhere, so everything it links must be served by us."""
    page = client.get("/admin").text
    links = re.findall(r'(?:href|src)="(/assets/[^"]+)"', page)
    css = client.get("/assets/concord.css")
    assert "/assets/concord.css" in links and css.headers["cache-control"] == "no-cache"
    assert "url(" not in css.text and "@import" not in css.text
    for path in links:
        assert client.get(path).status_code == 200, path


def test_demo_state_filters_by_status(client, pay, drain, monkeypatch):
    from app import demo
    monkeypatch.setattr(config, "DEMO_MERCHANT", "m1")
    monkeypatch.setattr(demo, "http", httpx.Client(base_url=config.MOCKS_URL))
    pay()
    pay(payment_method="pm_declined")
    drain()
    waiting = pay().json()["id"]
    assert len(demo.state()["payments"]) == 3
    assert [p["status"] for p in demo.state("failed")["payments"]] == ["failed"]
    assert [p["id"] for p in demo.state("processing")["payments"]] == [waiting]  # created counts as processing

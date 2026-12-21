import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import psycopg
import pytest

from app import cache, config, db, processor, providers, states, webhooks, worker
from mocks import server as mocks


def status(client, pid):
    return client.get(f"/v1/payments/{pid}").json()["status"]


def q(sql, *args):
    with db.tx() as c:
        return c.execute(sql, args).fetchall()


# ---- API and idempotency ---------------------------------------------------------------------------

def test_happy_path(client, pay, drain, charges):
    r = pay()
    assert r.status_code == 202 and r.json()["status"] == "created"
    drain()
    p = client.get(f"/v1/payments/{r.json()['id']}").json()
    assert (p["status"], p["provider"]) == ("succeeded", "atlas")
    assert len(charges()) == 1 and mocks.shop["received"] == 1
    types = [e["type"] for e in client.get(f"/v1/payments/{p['id']}/events").json()["data"]]
    assert types == ["payment.created", "attempt.started", "payment.processing", "attempt.succeeded", "payment.succeeded"]


def test_fifty_simultaneous_duplicates_make_one_payment(pay, drain, charges):
    with ThreadPoolExecutor(50) as ex:
        rs = list(ex.map(lambda _: pay(key="same"), range(50)))
    assert {r.status_code for r in rs} == {202} and len({r.json()["id"] for r in rs}) == 1
    assert sum("idempotent-replayed" not in r.headers for r in rs) == 1
    drain()
    assert len(charges()) == 1


def test_key_reuse_with_a_different_body_is_rejected(pay):
    pay(key="a")
    r = pay(key="a", amount=1)
    assert r.status_code == 422 and r.json()["error"]["code"] == "idempotency_mismatch"


def test_keys_are_private_to_each_merchant(client, pay):
    a = pay(key="a").json()["id"]
    client.headers["Authorization"] = "Bearer key2"
    assert pay(key="a").json()["id"] != a
    assert client.get(f"/v1/payments/{a}").status_code == 404


def test_cached_payment_is_not_visible_to_another_merchant(client, pay):
    pid = pay().json()["id"]
    client.get(f"/v1/payments/{pid}")
    assert client.get(f"/v1/payments/{pid}").headers["x-cache"] == "hit"
    client.headers["Authorization"] = "Bearer key2"
    assert client.get(f"/v1/payments/{pid}").status_code == 404


@pytest.mark.parametrize("bad", [{"amount": 0}, {"amount": -5}, {"amount": 1.5}, {"amount": "5"}, {"currency": "XXX"},
                                 {"surprise": 1}])
def test_bad_input(pay, bad):
    assert pay(**bad).status_code == 422


def test_auth_and_required_key(client):
    assert client.post("/v1/payments", json={"amount": 1, "currency": "INR", "payment_method": "x"}).status_code == 422
    client.headers["Authorization"] = "Bearer nope"
    assert client.get("/v1/payments").status_code == 401


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(config, "RATE_LIMIT", 3)
    assert 429 in [client.get("/v1/payments").status_code for _ in range(10)]


def test_pagination(client, pay):
    ids = [pay().json()["id"] for _ in range(5)][::-1]
    first = [p["id"] for p in client.get("/v1/payments?limit=2").json()["data"]]
    rest = [p["id"] for p in client.get(f"/v1/payments?before={first[-1]}").json()["data"]]
    assert first + rest == ids


# ---- Failure handling ------------------------------------------------------------------------------

def test_decline_is_final(client, pay, drain, charges):
    pid = pay(payment_method="pm_declined").json()["id"]
    drain()
    assert client.get(f"/v1/payments/{pid}").json()["failure_code"] == "insufficient_funds"
    assert len(q("SELECT 1 FROM attempts")) == 1 and not charges()


def test_failover_when_a_provider_definitely_refused(client, pay, drain, charges):
    mocks.mode["atlas"] = "down"
    pid = pay().json()["id"]
    drain()
    assert client.get(f"/v1/payments/{pid}").json()["provider"] == "birch" and len(charges()) == 1


def test_lost_reply_never_fails_over(client, pay, drain, charges):
    """Atlas takes the money but we never hear back. Moving to Birch here would charge the customer twice."""
    mocks.mode["atlas"] = "lost"
    pid = pay().json()["id"]
    worker.run_one()
    assert len(charges()) == 1 and status(client, pid) == "processing"
    for _ in range(3):
        time.sleep(0.06)
        worker.run_one()
    mocks.mode["atlas"] = "healthy"
    drain()
    assert status(client, pid) == "succeeded"
    assert len(charges()) == 1 and not mocks.book["birch"]


def test_refusal_after_a_lost_reply_is_still_unknown(client, pay, drain, charges):
    """First send took the money and timed out; the resend gets 'not processed'. That says nothing about the first."""
    mocks.mode["atlas"] = "lost"
    pid = pay().json()["id"]
    worker.run_one()
    mocks.mode["atlas"] = "down"
    time.sleep(0.06)
    worker.run_one()
    assert q("SELECT status FROM attempts") == [{"status": "unknown"}]
    mocks.mode["atlas"] = "healthy"
    drain()
    assert status(client, pid) == "succeeded" and len(charges()) == 1 and not mocks.book["birch"]


def test_unanswered_payment_is_flagged_then_still_resolves(client, pay, drain):
    mocks.mode["atlas"] = "hang"
    pid = pay().json()["id"]
    end = time.time() + 6
    while status(client, pid) != "requires_review" and time.time() < end:
        if not worker.run_one():
            time.sleep(0.01)
    assert status(client, pid) == "requires_review"
    mocks.mode["atlas"] = "healthy"
    drain()
    assert status(client, pid) == "succeeded"


def test_gives_up_when_every_provider_refuses(client, pay, drain, charges):
    mocks.mode.update(atlas="down", birch="down")
    pid = pay().json()["id"]
    drain()
    assert client.get(f"/v1/payments/{pid}").json()["failure_code"] == "provider_unavailable"
    assert len(q("SELECT 1 FROM attempts")) == config.MAX_ATTEMPTS and not charges()


@pytest.mark.parametrize("point", ["before_send", "after_send"])
def test_worker_crash_is_recovered_by_the_lease(client, pay, drain, charges, monkeypatch, point):
    class PowerCut(BaseException):
        pass

    def crash(*a, **k):
        if point == "after_send":
            real(*a, **k)
        raise PowerCut
    real = providers.charge
    monkeypatch.setattr(config, "JOB_LEASE", 0.2)
    pid = pay().json()["id"]
    monkeypatch.setattr(providers, "charge", crash)
    with pytest.raises(PowerCut):
        worker.run_one()
    assert status(client, pid) == "processing" and len(charges()) == (point == "after_send")
    monkeypatch.setattr(providers, "charge", real)
    drain()
    assert status(client, pid) == "succeeded" and len(charges()) == 1


def test_two_workers_on_the_same_payment(client, pay, drain, charges):
    """What happens when a slow worker outlives its lease."""
    pid = pay().json()["id"]
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda _: processor.process_payment(pid), range(8)))
    drain()
    assert status(client, pid) == "succeeded" and len(charges()) == 1
    assert len(q("SELECT 1 FROM ledger_entries")) == 2


def test_expired_payment_fails_without_charging(client, pay, drain, charges):
    pid = pay().json()["id"]
    q("UPDATE payments SET created_at = created_at - %s RETURNING id", timedelta(hours=1))
    drain()
    cache.r.flushdb()
    assert client.get(f"/v1/payments/{pid}").json()["failure_code"] == "expired" and not charges()


def test_breaker_opens_and_reroutes(client, pay, drain, monkeypatch):
    monkeypatch.setattr(config, "BREAKER_THRESHOLD", 3)
    mocks.mode["atlas"] = "down"
    for _ in range(3):
        pay()
    drain()
    assert cache.breaker_open("atlas")
    pay()
    drain()
    last = q("SELECT provider FROM attempts ORDER BY created_at DESC, seq DESC LIMIT 1")
    assert last[0]["provider"] == "birch" and q("SELECT count(*) n FROM attempts WHERE provider='atlas'")[0]["n"] == 3
    time.sleep(1.1)
    mocks.mode["atlas"] = "healthy"
    pid = pay().json()["id"]
    drain()
    assert client.get(f"/v1/payments/{pid}").json()["provider"] == "atlas"


def test_works_without_redis(client, pay, drain, monkeypatch):
    dead = cache.connect("redis://localhost:1")
    monkeypatch.setattr(cache, "r", dead)
    monkeypatch.setattr(cache, "_put", dead.register_script("return 1"))
    pid = pay().json()["id"]
    drain()
    assert status(client, pid) == "succeeded"


# ---- State machine, cancel, ledger, database guards ------------------------------------------------

def test_illegal_transitions_are_refused(client, pay, drain):
    pid = pay().json()["id"]
    drain()
    for to in ("created", "processing", "failed", "canceled", "succeeded"):
        with pytest.raises(states.IllegalTransition), db.tx() as c:
            states.transition(c, states.lock(c, pid), to)


def test_cancel(client, pay, drain, charges):
    pid = pay().json()["id"]
    assert client.post(f"/v1/payments/{pid}/cancel").json()["status"] == "canceled"
    drain()
    assert status(client, pid) == "canceled" and not charges()
    paid = pay().json()["id"]
    drain()
    assert client.post(f"/v1/payments/{paid}/cancel").status_code == 409


def test_database_itself_refuses_a_second_live_attempt(pay, drain):
    pid = pay().json()["id"]
    drain()
    with pytest.raises(psycopg.errors.UniqueViolation):
        q("INSERT INTO attempts (id, payment_id, seq, provider) VALUES ('x', %s, 2, 'birch') RETURNING id", pid)


def test_database_refuses_an_unbalanced_ledger():
    with pytest.raises(psycopg.errors.RaiseException):
        q("INSERT INTO ledger_entries (txn, account, amount, currency) VALUES ('t','a',5,'INR') RETURNING id")


def test_stale_cache_write_loses():
    cache.put_payment({"id": "p", "version": 3})
    cache.put_payment({"id": "p", "version": 2})
    assert cache.get_payment("p")["version"] == 3


# ---- Refunds ---------------------------------------------------------------------------------------

def refund(client, pid, key, **body):
    return client.post(f"/v1/payments/{pid}/refunds", json=body, headers={"Idempotency-Key": key})


def test_partial_then_full_refund(client, pay, drain):
    pid = pay().json()["id"]
    assert refund(client, pid, "early").status_code == 409
    drain()
    r = refund(client, pid, "r1", amount=2000).json()
    drain()
    assert status(client, pid) == "partially_refunded"
    assert client.get(f"/v1/refunds/{r['id']}").json()["status"] == "succeeded"
    assert refund(client, pid, "r2", amount=3001).json()["error"]["code"] == "refund_too_large"
    assert refund(client, pid, "r3").json()["amount"] == 3000
    drain()
    assert status(client, pid) == "refunded"
    assert all(r["s"] == 0 for r in q("SELECT sum(amount) s FROM ledger_entries GROUP BY account"))


def test_simultaneous_refunds_cannot_exceed_the_payment(client, pay, drain):
    pid = pay().json()["id"]
    drain()
    with ThreadPoolExecutor(10) as ex:
        codes = list(ex.map(lambda i: refund(client, pid, f"r{i}", amount=2000).status_code, range(10)))
    assert codes.count(202) == 2 and codes.count(409) == 8


def test_refund_with_a_lost_reply_pays_out_once(client, pay, drain):
    pid = pay().json()["id"]
    drain()
    mocks.mode["atlas"] = "lost"
    refund(client, pid, "r")
    worker.run_one()
    mocks.mode["atlas"] = "healthy"
    drain()
    assert status(client, pid) == "refunded"
    assert sum(v["id"].startswith("re_") for _, v in mocks.book["atlas"].values()) == 1


# ---- Webhooks --------------------------------------------------------------------------------------

def test_webhook_retries_until_the_merchant_is_back(client, pay, drain):
    mocks.shop["mode"] = "down"
    pay()
    for _ in range(3):
        worker.run_one()
        time.sleep(0.02)
    mocks.shop["mode"] = "healthy"
    drain()
    assert mocks.shop["received"] == 1 and mocks.shop["bad_signatures"] == 0


def test_dead_webhook_can_be_sent_again(client, pay, drain):
    mocks.shop["mode"] = "down"
    pay()
    drain()
    d = client.get("/v1/webhook-deliveries?status=dead").json()["data"][0]
    assert d["attempts"] == config.WEBHOOK_ATTEMPTS
    mocks.shop["mode"] = "healthy"
    assert client.post(f"/v1/webhook-deliveries/{d['id']}/redeliver").status_code == 202
    drain()
    assert list(mocks.shop["seen"]) == [d["event_id"]]


def test_signature_rejects_tampering_and_replay():
    now, body = int(time.time()), '{"a":1}'
    good = f"t={now},v1={webhooks.sign('s', now, body)}"
    assert webhooks.verify("s", good, body)
    assert not webhooks.verify("s", good, body + " ") and not webhooks.verify("other", good, body)
    old = now - 1000
    assert not webhooks.verify("s", f"t={old},v1={webhooks.sign('s', old, body)}", body)
    assert not webhooks.verify("s", "junk", body)

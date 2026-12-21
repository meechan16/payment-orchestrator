"""Logs, metrics, health checks and cleanup."""
import json
import logging

import psycopg
from prometheus_client import REGISTRY

from app import config, db, maintenance
from app.observability import JsonFormatter, bind, log_context


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0


def test_request_id_is_generated_and_echoed(client):
    r = client.get("/livez")
    assert r.headers["X-Request-Id"].startswith("req_")
    r = client.get("/livez", headers={"X-Request-Id": "trace-abc"})
    assert r.headers["X-Request-Id"] == "trace-abc"


def test_readiness_reports_postgres_and_redis(client):
    assert client.get("/readyz").json() == {"status": "ok", "postgres": "up", "redis": "up"}
    assert client.get("/health").status_code == 200


def test_metrics_count_requests_by_route_template(client, pay):
    before = sample("http_requests_total", method="POST", route="/v1/payments", status="202")
    pid = pay().json()["id"]
    client.get(f"/v1/payments/{pid}")
    body = client.get("/metrics").text
    assert sample("http_requests_total", method="POST", route="/v1/payments", status="202") == before + 1
    assert 'route="/v1/payments/{payment_id}"' in body and pid not in body
    assert "queue_ready_jobs 1.0" in body
    assert "payments_requires_review 0.0" in body


def test_metrics_token(client, monkeypatch):
    monkeypatch.setattr(config, "METRICS_TOKEN", "t0ken")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer t0ken"}).status_code == 200


def test_worker_metrics_follow_a_payment(pay, drain):
    ok = sample("provider_requests_total", provider="atlas", operation="charges", outcome="succeeded")
    done = sample("jobs_processed_total", kind="payment", result="done")
    succeeded = sample("payment_transitions_total", to="succeeded")
    pay()
    drain()
    assert sample("provider_requests_total", provider="atlas", operation="charges", outcome="succeeded") == ok + 1
    assert sample("jobs_processed_total", kind="payment", result="done") == done + 1
    assert sample("payment_transitions_total", to="succeeded") == succeeded + 1


def test_json_logs_carry_context():
    token = log_context.set({"request_id": "req_1"})
    try:
        bind(payment_id="pay_1")
        record = logging.LogRecord("api", logging.INFO, "", 0, "charged %s", ("ok",), None)
        record.status = 202
        line = json.loads(JsonFormatter().format(record))
    finally:
        log_context.reset(token)
    assert line["msg"] == "charged ok" and line["level"] == "info"
    assert (line["request_id"], line["payment_id"], line["status"]) == ("req_1", "pay_1", 202)


def test_cleanup_removes_only_old_finished_jobs_and_expired_keys(client, pay, drain):
    old, recent = pay(key="old").json()["id"], pay(key="recent").json()["id"]
    drain()
    pay(key="pending")  # its job is not done yet
    with db.tx() as c:
        c.execute("UPDATE jobs SET run_at = now() - interval '30 days' WHERE ref=%s OR done = false", (old,))
        c.execute("UPDATE idempotency_keys SET created_at = now() - interval '2 days' WHERE key='old'")

    assert maintenance.cleanup() == {"jobs": 1, "idempotency_keys": 1}
    with db.tx() as c:
        assert c.execute("SELECT count(*) n FROM jobs WHERE NOT done").fetchone()["n"] == 1
        assert {r["key"] for r in c.execute("SELECT key FROM idempotency_keys")} == {"recent", "pending"}
        assert c.execute("SELECT count(*) n FROM payments").fetchone()["n"] == 3  # the record is never deleted
    assert pay(key="recent").json()["id"] == recent
    assert pay(key="old").json()["id"] != old  # an expired key is a new request, as documented


def test_only_one_cleanup_runs_at_a_time(client):
    with psycopg.connect(config.DATABASE_URL) as other:
        other.execute("SELECT pg_advisory_xact_lock(%s)", (maintenance.LOCK,))
        assert maintenance.cleanup() is None

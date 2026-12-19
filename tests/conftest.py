"""Tests use a real Postgres, a real Redis and a real HTTP server for the outside world."""
import os
import socket
import threading
import time

os.environ.setdefault("DATABASE_URL", "postgresql://pay:pay@localhost:5432/pay_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
os.environ.update(MOCKS_URL=f"http://127.0.0.1:{PORT}", PROVIDER_TIMEOUT="0.3", MOCK_HANG="0.6", BACKOFF_BASE="0.01",
                  BACKOFF_CAP="0.05", BREAKER_OPEN="1", BREAKER_THRESHOLD="50", WEBHOOK_ATTEMPTS="4",
                  RATE_LIMIT="100000", WEBHOOK_TIMEOUT="1")

import pytest  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import cache, config, db, worker  # noqa: E402
from app.main import app  # noqa: E402
from mocks import server as mocks  # noqa: E402

assert "test" in config.DATABASE_URL, "refusing to wipe a database that is not a test database"


@pytest.fixture(scope="session")
def client():
    srv = uvicorn.Server(uvicorn.Config(mocks.app, port=PORT, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.02)
    db.pool.open(wait=True)
    with db.tx() as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    with TestClient(app) as tc:
        yield tc


@pytest.fixture(autouse=True)
def clean(client):
    with db.tx() as c:
        c.execute("TRUNCATE merchants CASCADE; TRUNCATE jobs, ledger_entries")
    cache.r.flushdb()
    for n in mocks.names:
        mocks.mode[n] = "healthy"
        mocks.book[n].clear()
    mocks.shop.update(mode="healthy", seen={}, received=0, bad_signatures=0)
    db.create_merchant("m1", "One", "key1", config.MOCKS_URL + "/shop", mocks.SECRET)
    db.create_merchant("m2", "Two", "key2", config.MOCKS_URL + "/shop", mocks.SECRET)
    client.headers["Authorization"] = "Bearer key1"


@pytest.fixture
def pay(client):
    n = iter(range(10**6))

    def make(key=None, **body):
        body = {"amount": 5000, "currency": "INR", "payment_method": "pm_card", **body}
        return client.post("/v1/payments", json=body, headers={"Idempotency-Key": key or f"k{next(n)}"})
    return make


@pytest.fixture
def drain():
    def run(seconds=8):
        """Work until no jobs are left."""
        end = time.time() + seconds
        while time.time() < end:
            if not worker.run_one():
                with db.tx() as c:
                    if not c.execute("SELECT 1 FROM jobs WHERE NOT done LIMIT 1").fetchone():
                        return
                time.sleep(0.01)
        raise AssertionError("jobs did not finish")
    return run


@pytest.fixture
def charges():
    """Successful charges according to the providers, not according to us."""
    return lambda: [v for book in mocks.book.values() for s, v in book.values() if s == 200 and v["id"].startswith("ch_")]

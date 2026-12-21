"""End-to-end chaos run: real processes, random provider faults, and workers killed with SIGKILL.

    python scripts/chaos.py [payments] [seconds_of_chaos]

Every payment is submitted twice at once. At the end the providers' own books are compared with ours.
Uses the pay_test database and wipes it.
"""
import os
import random
import signal
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import psycopg
import redis

N, CHAOS = int(sys.argv[1]) if len(sys.argv) > 1 else 500, float(sys.argv[2]) if len(sys.argv) > 2 else 30
ROOT = Path(__file__).parent.parent
DB = os.getenv("TEST_DATABASE_URL", "postgresql://pay:pay@localhost:5432/pay_test")
RDS = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/14")
assert "test" in DB
env = {**os.environ, "DATABASE_URL": DB, "REDIS_URL": RDS, "MOCKS_URL": "http://127.0.0.1:9100", "DEMO_MODE": "true",
       "PROVIDER_TIMEOUT": "0.5", "MOCK_HANG": "1", "JOB_LEASE": "3", "BACKOFF_BASE": "0.1", "BACKOFF_CAP": "2",
       "BREAKER_OPEN": "2", "WEBHOOK_ATTEMPTS": "100", "WEBHOOK_TIMEOUT": "1", "RATE_LIMIT": "100000",
       "WORKER_METRICS_PORT": "0", "LOG_FORMAT": "text"}
random.seed(int(os.getenv("SEED", 7)))


def start(*args):
    return subprocess.Popen([sys.executable, "-m", *args], cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


with psycopg.connect(DB, autocommit=True) as c:
    c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
redis.Redis.from_url(RDS).flushdb()
subprocess.run([sys.executable, "-m", "app.migrate"], cwd=ROOT, env=env, check=True, capture_output=True)
procs = [start("uvicorn", "mocks.server:app", "--port", "9100"), start("uvicorn", "app.main:app", "--port", "8100")]
workers = []
try:
    api = httpx.Client(base_url="http://127.0.0.1:8100", headers={"Authorization": "Bearer sk_demo"}, timeout=30,
                       limits=httpx.Limits(max_connections=40))
    mock = httpx.Client(base_url="http://127.0.0.1:9100", timeout=10)
    for _ in range(100):
        try:
            api.get("/health").raise_for_status()
            break
        except httpx.HTTPError:
            time.sleep(0.2)
    workers += [start("app.worker") for _ in range(3)]

    def submit(i):
        time.sleep(max(0, begin + CHAOS * 0.9 * i / N - time.time()))  # spread evenly over the chaos
        body = {"amount": random.randint(100, 10**6), "currency": "INR",
                "payment_method": "pm_declined" if i % 20 == 0 else "pm_card"}
        with ThreadPoolExecutor(2) as two:
            rs = list(two.map(lambda _: api.post("/v1/payments", json=body, headers={"Idempotency-Key": f"order-{i}"}),
                              range(2)))
        ids = {r.raise_for_status().json()["id"] for r in rs}
        assert len(ids) == 1, "duplicate created a second payment"

    kills, begin = 0, time.time()
    with ThreadPoolExecutor(40) as ex:
        futures = [ex.submit(submit, i) for i in range(N)]
        while time.time() - begin < CHAOS:
            time.sleep(random.uniform(0.5, 1.5))
            mock.put(f"/_control/{random.choice(['atlas', 'birch'])}/{random.choice(['healthy', 'down', 'hang', 'lost', 'flaky'])}")
            mock.put(f"/_control/shop/{random.choice(['healthy', 'down', 'flaky'])}")
            k = random.randrange(3)
            workers[k].send_signal(signal.SIGKILL)
            workers[k].wait()
            workers[k] = start("app.worker")
            kills += 1
        for f in futures:
            f.result()
    for t in ("atlas", "birch", "shop"):
        mock.put(f"/_control/{t}/healthy")

    with psycopg.connect(DB, autocommit=True) as c:
        def one(sql):
            row = c.execute(sql).fetchone()
            assert row is not None
            return row[0]
        end = time.time() + 120
        while one("SELECT count(*) FROM jobs WHERE NOT done") and time.time() < end:
            time.sleep(0.3)
        books = mock.get("/_control/charges").json()
        taken = [a for b in books.values() for a in b]
        owner: dict[str, str] = dict(c.execute("SELECT id, payment_id FROM attempts").fetchall())
        ok = {r[0] for r in c.execute("SELECT id FROM attempts WHERE status='succeeded'")}
        hook = mock.get("/_control").json()
        statuses: dict[str, int] = dict(c.execute("SELECT status, count(*) FROM payments GROUP BY 1").fetchall())
        sends, attempts = one("SELECT sum(sends), count(*) FROM attempts"), one("SELECT count(*) FROM attempts")
        checks = {
            "one payment per order": one("SELECT count(*) FROM payments") == N,
            "every payment reached a final state": set(statuses) <= {"succeeded", "failed"},
            "no customer charged twice": max(Counter(owner[a] for a in taken).values(), default=0) <= 1,
            "every charge taken is recorded as succeeded": set(taken) == ok,
            "ledger has two entries per charge and sums to zero":
                (one("SELECT count(*) FROM ledger_entries"), one("SELECT coalesce(sum(amount),0) FROM ledger_entries")) == (2 * len(ok), 0),
            "every webhook event arrived": hook["unique"] == one("SELECT count(*) FROM webhook_deliveries"),
            "no bad webhook signatures": hook["bad_signatures"] == 0,
        }
    print(f"{N} orders, each sent twice. {kills} workers killed. Final: {statuses}")
    print(f"{attempts} provider attempts, {sends} sends. Webhooks: {hook['unique']} events, {hook['received']} deliveries")
    for name, passed in checks.items():
        print(("PASS  " if passed else "FAIL  ") + name)
    sys.exit(not all(checks.values()))
finally:
    for p in procs + workers:
        p.kill()

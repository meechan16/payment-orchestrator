"""Load test: merchants creating payments and reading them back.

    RATE_LIMIT=100000 docker compose up --build -d     # the default limit is 100 requests/s per merchant
    locust -f loadtest/locustfile.py --host http://localhost:8000 --headless -u 50 -r 10 -t 2m

Every payment gets a fresh Idempotency-Key, and one in ten requests repeats an earlier key to exercise the replay path.
"""
import os
import random
import uuid

from locust import FastHttpUser, between, task

AUTH = {"Authorization": f"Bearer {os.getenv('API_KEY', 'sk_demo')}"}


class Merchant(FastHttpUser):
    wait_time = between(0.05, 0.2)

    def on_start(self):
        self.sent: list[tuple[str, dict]] = []
        self.created: list[str] = []

    def _create(self, key, body):
        with self.client.post("/v1/payments", json=body, headers={**AUTH, "Idempotency-Key": key},
                              name="POST /v1/payments", catch_response=True) as r:
            if r.status_code == 202:
                self.created.append(r.json()["id"])
                r.success()
            else:
                r.failure(f"HTTP {r.status_code}")

    @task(6)
    def create_payment(self):
        body = {"amount": random.randint(100, 500_000), "currency": "INR", "payment_method": "pm_card"}
        key = f"load-{uuid.uuid4()}"
        self.sent.append((key, body))
        self._create(key, body)

    @task(1)
    def retry_payment(self):
        if self.sent:
            self._create(*random.choice(self.sent))

    @task(3)
    def read_payment(self):
        if self.created:
            self.client.get(f"/v1/payments/{random.choice(self.created)}", headers=AUTH,
                        name="GET /v1/payments/{id}")

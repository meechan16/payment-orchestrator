"""Logs and metrics shared by the API and the workers.

Logs are one JSON object per line, tagged with whatever the current request or job is about, so a payment can be
followed across processes by grepping its id. Metrics use the Prometheus client; the API serves them at /metrics
and each worker on its own port.
"""
import json
import logging
import os
import time
from contextvars import ContextVar
from typing import Any

from prometheus_client import Counter, Gauge, Histogram
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

# What the current log lines are about. Set per request in the API and per job in the worker.
log_context: ContextVar[dict[str, Any] | None] = ContextVar("log_context", default=None)


def bind(**fields: Any) -> None:
    """Add fields to every log line written from here until the request or job ends."""
    log_context.set({**(log_context.get() or {}), **{k: v for k, v in fields.items() if v is not None}})


class JsonFormatter(logging.Formatter):
    RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime", "taskName"}

    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S") + f".{int(record.msecs):03d}Z",
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
            **(log_context.get() or {}),
            **{k: v for k, v in vars(record).items() if k not in self.RESERVED},
        }
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def setup_logging() -> None:
    """LOG_FORMAT=json (the default) for machines, LOG_FORMAT=text for reading in a terminal."""
    handler = logging.StreamHandler()
    if os.getenv("LOG_FORMAT", "json") == "text":
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    else:
        formatter = JsonFormatter()
        formatter.converter = time.gmtime
        handler.setFormatter(formatter)
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(), handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):  # send uvicorn's lines through the same format
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    for noisy in ("httpx", "uvicorn.access"):  # the API writes its own access line, with the request id
        logging.getLogger(noisy).setLevel("WARNING")


# ---- metrics -------------------------------------------------------------------------------------

LATENCY = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)

HTTP_REQUESTS = Counter("http_requests_total", "API requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram("http_request_duration_seconds", "API request latency", ["method", "route"], buckets=LATENCY)
TRANSITIONS = Counter("payment_transitions_total", "Payment status changes", ["to"])
PROVIDER_CALLS = Counter("provider_requests_total", "Calls to payment providers", ["provider", "operation", "outcome"])
PROVIDER_LATENCY = Histogram("provider_request_duration_seconds", "Provider call latency", ["provider", "operation"],
                             buckets=LATENCY)
JOBS = Counter("jobs_processed_total", "Jobs run by workers", ["kind", "result"])
JOB_LATENCY = Histogram("job_duration_seconds", "Time to run one job", ["kind"], buckets=LATENCY)
WEBHOOKS = Counter("webhook_deliveries_total", "Webhook delivery attempts", ["result"])
REDIS_ERRORS = Counter("redis_errors_total", "Redis calls that failed and fell back", ["operation"])
CLEANED = Counter("cleanup_deleted_rows_total", "Rows removed by the cleanup task", ["table"])
WORKER_HEARTBEAT = Gauge("worker_last_heartbeat_timestamp_seconds", "When a worker loop last checked for work")


class QueueCollector(Collector):
    """Numbers that live in Postgres, read at scrape time. Registered by the API only."""

    def collect(self):
        from .db import tx
        try:
            with tx() as c:
                q = c.execute("""SELECT count(*) AS ready,
                                        coalesce(extract(epoch FROM now() - min(run_at)), 0) AS oldest
                                 FROM jobs WHERE NOT done AND run_at <= now()""").fetchone()
                review = c.execute("SELECT count(*) AS n FROM payments WHERE status='requires_review'").fetchone()
                dead = c.execute("SELECT count(*) AS n FROM webhook_deliveries WHERE status='dead'").fetchone()
        except Exception:  # never fail a scrape; the up metric and API errors already show the outage
            logging.getLogger("metrics").warning("could not read queue metrics", exc_info=True)
            return
        yield GaugeMetricFamily("queue_ready_jobs", "Jobs waiting for a worker", value=q["ready"])
        yield GaugeMetricFamily("queue_oldest_ready_job_age_seconds", "How long the oldest ready job has waited",
                                value=float(q["oldest"]))
        yield GaugeMetricFamily("payments_requires_review", "Payments waiting for a person", value=review["n"])
        yield GaugeMetricFamily("webhook_deliveries_dead", "Webhooks that ran out of attempts", value=dead["n"])

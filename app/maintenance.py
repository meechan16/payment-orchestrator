"""Housekeeping that keeps the tables from growing forever. Workers run it; one at a time, by advisory lock."""
import logging

from . import config
from .db import tx
from .observability import CLEANED

log = logging.getLogger("maintenance")
LOCK = 727275
BATCH = 5000


def _delete_in_batches(table, where, params):
    """Small batches, each its own transaction, so a big backlog never holds long locks."""
    total = 0
    while True:
        with tx() as c:
            n = c.execute(f"DELETE FROM {table} WHERE ctid IN (SELECT ctid FROM {table} WHERE {where} LIMIT {BATCH})",
                          params).rowcount
        total += n
        if n < BATCH:
            break
    if total:
        CLEANED.labels(table).inc(total)
    return total


def cleanup():
    """Delete finished jobs and expired idempotency keys. Returns rows deleted per table, or None if another
    worker is already doing it.

    Payments, attempts, refunds, events, webhook deliveries and the ledger are never deleted: they are the record.
    """
    with tx() as c:
        if not c.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (LOCK,)).fetchone()["ok"]:
            return None
        deleted = {
            "jobs": _delete_in_batches("jobs", "done AND run_at < now() - make_interval(days => %s)",
                                       (int(config.JOB_RETENTION_DAYS),)),
            "idempotency_keys": _delete_in_batches(
                "idempotency_keys", "created_at < now() - make_interval(hours => %s)",
                (int(config.IDEMPOTENCY_KEY_TTL_HOURS),)),
        }
    log.info("cleanup finished", extra={"deleted": deleted})
    return deleted

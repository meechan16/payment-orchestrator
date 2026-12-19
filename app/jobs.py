"""A small durable queue on Postgres. Jobs run at least once, so handlers must be safe to repeat."""
import random

from . import config


class Retry(Exception):
    def __init__(self, reason, delay):
        super().__init__(reason)
        self.delay = delay


def backoff(n):
    """Exponential backoff with jitter: the n-th retry waits 50-100% of base * 2^n, up to the cap."""
    return min(config.BACKOFF_CAP, config.BACKOFF_BASE * 2 ** min(n, 20)) * random.uniform(0.5, 1)


def enqueue(c, kind, ref):
    c.execute("INSERT INTO jobs (kind, ref) VALUES (%s,%s)", (kind, ref))


def claim(c):
    """Take one ready job under a lease. If this worker dies, the lease expires and another takes over."""
    return c.execute("""
        UPDATE jobs SET claims = claims + 1, locked_until = now() + make_interval(secs => %s)
        WHERE id = (SELECT id FROM jobs
                    WHERE NOT done AND run_at <= now() AND (locked_until IS NULL OR locked_until < now())
                    ORDER BY run_at LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING *""", (config.JOB_LEASE,)).fetchone()


def finish(c, job):
    c.execute("UPDATE jobs SET done=true, locked_until=NULL, last_error=NULL WHERE id=%s AND claims=%s",
              (job["id"], job["claims"]))


def reschedule(c, job, error, delay):
    # The claims check stops a worker whose lease expired from touching a job someone else now owns.
    c.execute("""UPDATE jobs SET run_at = now() + make_interval(secs => %s), locked_until=NULL, last_error=%s
                 WHERE id=%s AND claims=%s""", (delay, str(error)[:500], job["id"], job["claims"]))

"""Runs queued jobs. Start as many of these processes as you like: python -m app.worker"""
import contextlib
import logging
import signal
import threading
import time
from pathlib import Path

from prometheus_client import start_http_server

from . import config, db, maintenance
from .jobs import Retry, backoff, claim, finish, reschedule
from .observability import JOB_LATENCY, JOBS, WORKER_HEARTBEAT, log_context, setup_logging
from .processor import process_payment, process_refund
from .webhooks import deliver

log = logging.getLogger("worker")
HANDLERS = {"payment": process_payment, "refund": process_refund, "webhook": deliver}


def run_one():
    """Claim and run one job. Returns False when there is nothing to do."""
    with db.tx() as c:
        job = claim(c)
    if not job:
        return False
    token = log_context.set({"job_id": job["id"], "job_kind": job["kind"], "ref": job["ref"], "claim": job["claims"]})
    start = time.perf_counter()
    result = "done"
    try:
        HANDLERS[job["kind"]](job["ref"])
    except Retry as e:
        result = "retry"
        log.info("retrying in %.2fs: %s", e.delay, e)
        with db.tx() as c:
            reschedule(c, job, e, e.delay)
    except Exception as e:  # a bug or an outage must never lose a payment, so keep trying
        result = "crashed"
        log.exception("job crashed")
        with db.tx() as c:
            reschedule(c, job, repr(e), backoff(job["claims"]))
    else:
        with db.tx() as c:
            finish(c, job)
    finally:
        JOBS.labels(job["kind"], result).inc()
        JOB_LATENCY.labels(job["kind"]).observe(time.perf_counter() - start)
        log_context.reset(token)
    return True


def heartbeat():
    WORKER_HEARTBEAT.set_to_current_time()
    with contextlib.suppress(OSError):
        Path(config.HEARTBEAT_FILE).touch()


def loop(stop):
    while not stop.is_set():
        heartbeat()
        try:
            if not run_one():
                stop.wait(config.WORKER_IDLE_SLEEP)
        except Exception:  # database unreachable: the lease will return the job later
            log.exception("worker loop error")
            stop.wait(1)


def housekeeping(stop):
    while not stop.wait(config.CLEANUP_INTERVAL):
        try:
            maintenance.cleanup()
        except Exception:
            log.exception("cleanup failed; will try again next interval")


def start(stop):
    """Start the job threads and housekeeping. Returns the threads; set stop to wind them down."""
    threads = [threading.Thread(target=loop, args=(stop,), name=f"worker-{i}") for i in range(config.WORKER_THREADS)]
    if config.CLEANUP_INTERVAL > 0:
        threads.append(threading.Thread(target=housekeeping, args=(stop,), daemon=True, name="housekeeping"))
    for t in threads:
        t.start()
    log.info("worker ready", extra={"threads": len(threads)})
    return threads


def main():
    setup_logging()
    config.validate()
    db.pool.open(wait=True, timeout=60)
    db.check_schema()
    if config.WORKER_METRICS_PORT:
        start_http_server(config.WORKER_METRICS_PORT)
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    threads = start(stop)
    for t in threads:
        if not t.daemon:
            t.join()  # on SIGTERM each thread finishes its current job first
    log.info("worker stopped")
    db.pool.close()


if __name__ == "__main__":
    main()

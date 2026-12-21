"""Runs queued jobs. Start as many of these processes as you like: python -m app.worker"""
import logging
import os
import signal
import threading

from . import config, db
from .jobs import Retry, backoff, claim, finish, reschedule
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
    try:
        HANDLERS[job["kind"]](job["ref"])
    except Retry as e:
        with db.tx() as c:
            reschedule(c, job, e, e.delay)
    except Exception as e:  # a bug or an outage must never lose a payment, so keep trying
        log.exception("job %s (%s %s) crashed", job["id"], job["kind"], job["ref"])
        with db.tx() as c:
            reschedule(c, job, repr(e), backoff(job["claims"]))
    else:
        with db.tx() as c:
            finish(c, job)
    return True


def loop(stop):
    while not stop.is_set():
        try:
            if not run_one():
                stop.wait(0.1)
        except Exception:  # database unreachable: the lease will return the job later
            log.exception("worker loop error")
            stop.wait(1)


def main():
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel("WARNING")
    config.validate()
    db.pool.open(wait=True, timeout=60)
    db.check_schema()
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    threads = [threading.Thread(target=loop, args=(stop,)) for _ in range(int(os.getenv("WORKER_THREADS", 8)))]
    for t in threads:
        t.start()
    log.info("worker ready with %d threads", len(threads))
    for t in threads:
        t.join()  # on SIGTERM each thread finishes its current job first
    db.pool.close()


if __name__ == "__main__":
    main()

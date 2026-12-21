"""Settings, all read from the environment. validate() refuses to start with unsafe ones."""
import os
from urllib.parse import urlsplit


def _f(key: str, default: float) -> float:
    return float(os.getenv(key, default))


APP_ENV = os.getenv("APP_ENV", "development")   # development | production
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://pay:pay@localhost:5432/pay")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
MOCKS_URL = os.getenv("MOCKS_URL", "http://localhost:9000")
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"
DEMO_MERCHANT = "mer_demo"
DEMO_API_KEY = os.getenv("DEMO_API_KEY", "sk_demo")
DEMO_WEBHOOK_SECRET = os.getenv("DEMO_WEBHOOK_SECRET", "whsec_demo")

METRICS_TOKEN = os.getenv("METRICS_TOKEN", "")    # if set, /metrics needs "Authorization: Bearer <token>"
WORKER_METRICS_PORT = int(os.getenv("WORKER_METRICS_PORT", "9200"))  # 0 turns the worker's metrics server off
HEARTBEAT_FILE = os.getenv("HEARTBEAT_FILE", "/tmp/worker-heartbeat")  # noqa: S108  touched while the loop runs

# Housekeeping, run by one worker at a time.
CLEANUP_INTERVAL = _f("CLEANUP_INTERVAL", 300)              # seconds between runs; 0 turns it off
JOB_RETENTION_DAYS = _f("JOB_RETENTION_DAYS", 7)            # finished jobs are kept this long for debugging
IDEMPOTENCY_KEY_TTL_HOURS = _f("IDEMPOTENCY_KEY_TTL_HOURS", 24)  # after this a reused key is a new request

# Tried in this order while healthy.
PROVIDERS = {name: f"{MOCKS_URL}/{name}" for name in os.getenv("PROVIDERS", "atlas,birch").split(",")}

PROVIDER_TIMEOUT = _f("PROVIDER_TIMEOUT", 2)
WEBHOOK_TIMEOUT = _f("WEBHOOK_TIMEOUT", 5)
BACKOFF_BASE = _f("BACKOFF_BASE", 0.5)
BACKOFF_CAP = _f("BACKOFF_CAP", 60)
JOB_LEASE = _f("JOB_LEASE", 30)                 # must exceed PROVIDER_TIMEOUT and WEBHOOK_TIMEOUT
PAYMENT_TTL = _f("PAYMENT_TTL", 900)            # give up if no provider accepts within this window
MAX_ATTEMPTS = int(_f("MAX_ATTEMPTS", 5))       # definite provider failures before the payment fails
REVIEW_AFTER = int(_f("REVIEW_AFTER", 6))       # unanswered sends before a human is alerted
WEBHOOK_ATTEMPTS = int(_f("WEBHOOK_ATTEMPTS", 10))
BREAKER_THRESHOLD = int(_f("BREAKER_THRESHOLD", 5))
BREAKER_WINDOW = int(_f("BREAKER_WINDOW", 30))
BREAKER_OPEN = int(_f("BREAKER_OPEN", 10))
RATE_LIMIT = int(_f("RATE_LIMIT", 100))         # requests per merchant per second

# Values that ship in this repository. Fine on a laptop, never on a server.
PLACEHOLDER_SECRETS = {"pay", "sk_demo", "whsec_demo"}


class ConfigError(Exception):
    pass


def problems() -> list[str]:
    """Everything wrong with the current settings; empty when it is safe to start."""
    found = []
    if APP_ENV not in ("development", "production"):
        found.append(f"APP_ENV must be development or production, not {APP_ENV!r}")
    if max(PROVIDER_TIMEOUT, WEBHOOK_TIMEOUT) >= JOB_LEASE:
        found.append("JOB_LEASE must be longer than PROVIDER_TIMEOUT and WEBHOOK_TIMEOUT, "
                     "or a second worker could take over a job that is still running")
    if IDEMPOTENCY_KEY_TTL_HOURS < 1:
        found.append("IDEMPOTENCY_KEY_TTL_HOURS must be at least 1, or clients retrying a request could pay twice")
    if REVIEW_AFTER < 1 or MAX_ATTEMPTS < 1 or WEBHOOK_ATTEMPTS < 1:
        found.append("REVIEW_AFTER, MAX_ATTEMPTS and WEBHOOK_ATTEMPTS must be at least 1")
    if APP_ENV == "production":
        if urlsplit(DATABASE_URL).password in PLACEHOLDER_SECRETS:
            found.append("DATABASE_URL uses the placeholder password from docker-compose.yml")
        if DEMO_MODE and (DEMO_API_KEY in PLACEHOLDER_SECRETS or DEMO_WEBHOOK_SECRET in PLACEHOLDER_SECRETS):
            found.append("DEMO_MODE in production needs its own DEMO_API_KEY and DEMO_WEBHOOK_SECRET")
    return found


def validate() -> None:
    if found := problems():
        raise ConfigError("Refusing to start:\n  - " + "\n  - ".join(found))

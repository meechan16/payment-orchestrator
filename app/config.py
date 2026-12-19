import os

_f = lambda k, d: float(os.getenv(k, d))

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://pay:pay@localhost:5432/pay")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
MOCKS_URL = os.getenv("MOCKS_URL", "http://localhost:9000")
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"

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

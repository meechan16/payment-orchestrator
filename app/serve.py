"""Start the API. With EMBEDDED_WORKER and EMBEDDED_MOCKS it is the whole system in one process.

    python -m app.serve

One process is how the free live demo runs (Render's free plan gives one web service and no background workers).
Bigger deployments run the API, workers and the migration as separate processes instead; see the README.
"""
import os

import uvicorn


def main():
    port = int(os.getenv("PORT", "8000"))
    if os.getenv("EMBEDDED_MOCKS", "false").lower() == "true":
        os.environ.setdefault("MOCKS_URL", f"http://127.0.0.1:{port}/_mocks")
    if os.getenv("MIGRATE_ON_START", "false").lower() == "true":
        from . import migrate
        migrate.main()
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, proxy_headers=True,  # noqa: S104  inside a container
                forwarded_allow_ips="*", server_header=False, log_config=None)


if __name__ == "__main__":
    main()

import uuid

from fastapi import FastAPI
from starlette.middleware.base import BaseHTTPMiddleware

import structlog

from concord_orchestrator.api.router import api_router
from concord_orchestrator.core.config import get_settings
from concord_orchestrator.core.logging import configure_logging


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        correlation_id = request.headers.get("X-Correlation-ID", str(uuid.uuid4()))
        structlog.contextvars.bind_contextvars(correlation_id=correlation_id)
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = correlation_id
        structlog.contextvars.clear_contextvars()
        return response


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Concord Orchestrator",
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
    )
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(api_router, prefix="/v1")
    return app


app = create_app()

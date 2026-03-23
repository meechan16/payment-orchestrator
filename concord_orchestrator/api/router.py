from fastapi import APIRouter

from concord_orchestrator.api.routes.health import router as health_router
from concord_orchestrator.api.routes.payments import router as payments_router
from concord_orchestrator.api.routes.webhooks import router as webhooks_router

api_router = APIRouter()
api_router.include_router(health_router, tags=["health"])
api_router.include_router(payments_router, prefix="/payments", tags=["payments"])
api_router.include_router(webhooks_router, prefix="/webhooks", tags=["webhooks"])

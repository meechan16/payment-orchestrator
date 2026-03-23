from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from concord_orchestrator.core.security import verify_webhook_signature
from concord_orchestrator.db.session import get_db_session
from concord_orchestrator.schemas.webhooks import GatewayWebhookPayload
from concord_orchestrator.services.webhook_service import WebhookService

router = APIRouter()

WEBHOOK_SECRETS = {
    "mock-primary": "mock-primary-secret",
    "mock-secondary": "mock-secondary-secret",
}


@router.post("/{gateway_name}", status_code=status.HTTP_202_ACCEPTED)
async def handle_webhook(
    gateway_name: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    x_gateway_signature: str | None = Header(default=None),
) -> dict[str, str]:
    body = await request.body()
    secret = WEBHOOK_SECRETS.get(gateway_name)
    if not secret or not x_gateway_signature:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing webhook signature")
    if not verify_webhook_signature(body, x_gateway_signature, secret):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature")

    payload = GatewayWebhookPayload.model_validate_json(body)
    duplicate, payment_id = await WebhookService().record_and_apply(
        session=session,
        gateway_name=gateway_name,
        payload=payload,
        raw_body=body,
    )
    return {"status": "duplicate" if duplicate else "accepted", "payment_id": payment_id or ""}

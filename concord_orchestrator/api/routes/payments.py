from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from concord_orchestrator.core.config import get_settings
from concord_orchestrator.core.security import AuthContext, require_api_key
from concord_orchestrator.db.session import get_db_session, get_redis_client
from concord_orchestrator.schemas.payments import PaymentCreateRequest, PaymentResponse
from concord_orchestrator.services.payment_service import PaymentService

router = APIRouter()


@router.post("", response_model=PaymentResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_payment(
    payload: PaymentCreateRequest,
    response: Response,
    auth: AuthContext = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
    redis_client: Redis = Depends(get_redis_client),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> PaymentResponse:
    if not idempotency_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Idempotency-Key")

    service = PaymentService(settings=get_settings(), redis_client=redis_client)
    try:
        merchant = await service.authenticate_merchant(session, auth.merchant_api_key)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    result = await service.create_payment(
        session=session,
        merchant=merchant,
        idempotency_key=idempotency_key,
        request=payload,
    )

    if result.is_duplicate:
        response.status_code = status.HTTP_200_OK

    return service.to_response(result.payment)


@router.get("/{payment_id}", response_model=PaymentResponse)
async def get_payment(
    payment_id: str,
    auth: AuthContext = Depends(require_api_key),
    session: AsyncSession = Depends(get_db_session),
    redis_client: Redis = Depends(get_redis_client),
) -> PaymentResponse:
    service = PaymentService(settings=get_settings(), redis_client=redis_client)
    try:
        merchant = await service.authenticate_merchant(session, auth.merchant_api_key)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    payment = await service.get_payment(session=session, merchant_id=merchant.id, payment_id=payment_id)
    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")
    return service.to_response(payment)

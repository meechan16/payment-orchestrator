from __future__ import annotations

import hashlib
from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from concord_orchestrator.core.config import Settings
from concord_orchestrator.core.idempotency import IdempotencyService
from concord_orchestrator.core.time import utc_now
from concord_orchestrator.db.models import (
    IdempotencyRecord,
    Merchant,
    MerchantApiKey,
    PaymentEvent,
    PaymentRequest,
)
from concord_orchestrator.domain.enums import PaymentEventType, PaymentState
from concord_orchestrator.domain.state_machine import PaymentStateMachine
from concord_orchestrator.schemas.payments import PaymentCreateRequest, PaymentResponse
from concord_orchestrator.services.outbox_service import OutboxService


@dataclass(frozen=True)
class CreatePaymentResult:
    payment: PaymentRequest
    is_duplicate: bool


class PaymentService:
    def __init__(self, *, settings: Settings, redis_client: Redis) -> None:
        self.settings = settings
        self.redis_client = redis_client
        self.state_machine = PaymentStateMachine()
        self.idempotency_service = IdempotencyService(redis_client, settings)
        self.outbox_service = OutboxService()

    async def authenticate_merchant(self, session: AsyncSession, api_key: str) -> Merchant:
        key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        api_key_row = await session.scalar(
            select(MerchantApiKey).where(
                MerchantApiKey.key_hash == key_hash,
                MerchantApiKey.status == "ACTIVE",
            )
        )
        if not api_key_row:
            raise ValueError("Invalid merchant API key")
        merchant = await session.get(Merchant, api_key_row.merchant_id)
        if not merchant:
            raise ValueError("Merchant not found")
        return merchant

    async def create_payment(
        self,
        *,
        session: AsyncSession,
        merchant: Merchant,
        idempotency_key: str,
        request: PaymentCreateRequest,
    ) -> CreatePaymentResult:
        request_hash = hashlib.sha256(request.model_dump_json().encode("utf-8")).hexdigest()
        reservation = await self.idempotency_service.reserve(
            session=session,
            merchant_id=merchant.id,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        if not reservation.reserved and reservation.existing_payment_id:
            existing = await session.get(PaymentRequest, reservation.existing_payment_id)
            if not existing:
                raise RuntimeError("Idempotency record points to missing payment")
            return CreatePaymentResult(payment=existing, is_duplicate=True)

        current_time = utc_now()
        payment = PaymentRequest(
            merchant_id=merchant.id,
            merchant_reference=request.merchant_reference,
            idempotency_key=idempotency_key,
            amount_minor=request.amount_minor,
            currency=request.currency.upper(),
            current_state=PaymentState.CREATED.value,
            metadata_json=request.metadata,
            created_at=current_time,
            updated_at=current_time,
        )
        session.add(payment)
        await session.flush()

        transition = self.state_machine.apply(PaymentState.CREATED, PaymentEventType.PAYMENT_CREATED)
        session.add(
            PaymentEvent(
                payment_id=payment.id,
                event_type=transition.event_type.value,
                previous_state=transition.previous_state.value,
                next_state=transition.next_state.value,
                event_payload={"capture": request.capture},
                occurred_at=current_time,
            )
        )
        session.add(
            IdempotencyRecord(
                merchant_id=merchant.id,
                scope_key=self.idempotency_service.build_scope_key(merchant.id, idempotency_key),
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                payment_id=payment.id,
                created_at=current_time,
            )
        )
        await self.outbox_service.enqueue(
            session=session,
            topic="payment.execute",
            payload={
                "payment_id": payment.id,
                "merchant_id": merchant.id,
                "attempt_number": 1,
            },
        )
        await session.commit()
        await session.refresh(payment)
        return CreatePaymentResult(payment=payment, is_duplicate=False)

    async def get_payment(
        self,
        *,
        session: AsyncSession,
        merchant_id: str,
        payment_id: str,
    ) -> PaymentRequest | None:
        payment = await session.get(PaymentRequest, payment_id)
        if not payment or payment.merchant_id != merchant_id:
            return None
        return payment

    @staticmethod
    def to_response(payment: PaymentRequest) -> PaymentResponse:
        return PaymentResponse(
            id=payment.id,
            merchant_id=payment.merchant_id,
            merchant_reference=payment.merchant_reference,
            amount_minor=payment.amount_minor,
            currency=payment.currency,
            state=payment.current_state,
            gateway=payment.selected_gateway,
            retry_count=payment.retry_count,
            latest_error_code=payment.latest_error_code,
            latest_error_message=payment.latest_error_message,
        )

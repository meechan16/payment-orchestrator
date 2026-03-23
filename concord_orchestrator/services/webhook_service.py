from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from concord_orchestrator.core.time import utc_now
from concord_orchestrator.db.models import PaymentEvent, PaymentRequest, WebhookDelivery
from concord_orchestrator.domain.enums import PaymentEventType, PaymentState
from concord_orchestrator.domain.state_machine import PaymentStateMachine
from concord_orchestrator.schemas.webhooks import GatewayWebhookPayload


class WebhookService:
    def __init__(self) -> None:
        self.state_machine = PaymentStateMachine()

    async def record_and_apply(
        self,
        *,
        session: AsyncSession,
        gateway_name: str,
        payload: GatewayWebhookPayload,
        raw_body: bytes,
    ) -> tuple[bool, str | None]:
        payload_hash = hashlib.sha256(raw_body).hexdigest()
        existing = await session.scalar(
            select(WebhookDelivery).where(
                WebhookDelivery.gateway_name == gateway_name,
                WebhookDelivery.gateway_event_id == payload.event_id,
            )
        )
        if existing:
            return True, None

        session.add(
            WebhookDelivery(
                gateway_name=gateway_name,
                gateway_event_id=payload.event_id,
                payload_hash=payload_hash,
                status="RECEIVED",
                received_at=utc_now(),
            )
        )

        payment = await session.scalar(
            select(PaymentRequest).where(
                PaymentRequest.gateway_payment_id == payload.gateway_payment_id
            )
        )
        if not payment:
            await session.commit()
            return False, None

        if payload.status.lower() == "captured":
            current_state = PaymentState(payment.current_state)
            transition = self.state_machine.apply(current_state, PaymentEventType.WEBHOOK_CONFIRMED)
            payment.current_state = transition.next_state.value
            payment.updated_at = utc_now()
            session.add(
                PaymentEvent(
                    payment_id=payment.id,
                    event_type=transition.event_type.value,
                    previous_state=transition.previous_state.value,
                    next_state=transition.next_state.value,
                    event_payload=payload.model_dump(),
                    occurred_at=utc_now(),
                )
            )
        await session.commit()
        return False, payment.id

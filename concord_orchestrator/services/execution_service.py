from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from concord_orchestrator.core.config import Settings
from concord_orchestrator.core.time import compute_backoff_seconds, utc_now
from concord_orchestrator.db.models import GatewayAttempt, PaymentEvent, PaymentRequest
from concord_orchestrator.domain.enums import GatewayDecision, PaymentEventType, PaymentState
from concord_orchestrator.domain.state_machine import PaymentStateMachine
from concord_orchestrator.gateways.base import GatewayChargeRequest
from concord_orchestrator.gateways.registry import GatewayRegistry
from concord_orchestrator.services.outbox_service import OutboxService


@dataclass(frozen=True)
class ExecutionOutcome:
    payment: PaymentRequest
    scheduled_retry: bool
    retry_delay_seconds: int | None = None


class PaymentExecutionService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.state_machine = PaymentStateMachine()
        self.gateway_registry = GatewayRegistry()
        self.outbox_service = OutboxService()

    async def process_payment(
        self,
        *,
        session: AsyncSession,
        payment: PaymentRequest,
        merchant_routing_gateway: str,
        capture: bool = True,
    ) -> ExecutionOutcome:
        gateway_name = payment.selected_gateway or merchant_routing_gateway
        adapter = self.gateway_registry.get(gateway_name)
        attempt_number = payment.retry_count + 1
        retry_delay: int | None = None
        is_terminal = False
        request = GatewayChargeRequest(
            payment_id=payment.id,
            merchant_id=payment.merchant_id,
            amount_minor=payment.amount_minor,
            currency=payment.currency,
            capture=capture,
            idempotency_key=payment.idempotency_key,
            metadata=payment.metadata_json,
        )
        response = await adapter.charge(request)
        current_time = utc_now()

        session.add(
            GatewayAttempt(
                payment_id=payment.id,
                gateway_name=gateway_name,
                attempt_number=attempt_number,
                status=response.decision.value,
                request_payload=request.__dict__,
                response_payload=response.raw_payload,
                gateway_reference=response.gateway_reference,
                created_at=current_time,
            )
        )

        payment.selected_gateway = gateway_name
        payment.gateway_payment_id = response.gateway_reference
        payment.updated_at = current_time

        if response.decision == GatewayDecision.AUTHORIZE:
            self._apply_transition(
                session=session,
                payment=payment,
                event_type=PaymentEventType.AUTHORIZATION_SUCCEEDED,
                payload=response.raw_payload,
            )
        elif response.decision == GatewayDecision.CAPTURE:
            self._apply_transition(
                session=session,
                payment=payment,
                event_type=PaymentEventType.CAPTURE_SUCCEEDED,
                payload=response.raw_payload,
            )
        elif response.decision == GatewayDecision.FAIL:
            payment.retry_count += 1
            payment.latest_error_code = response.error_code
            payment.latest_error_message = response.error_message
            is_terminal = payment.retry_count >= self.settings.payment_max_retry_count
            if is_terminal:
                self._apply_transition(
                    session=session,
                    payment=payment,
                    event_type=PaymentEventType.FAILED_PERMANENTLY,
                    payload=response.raw_payload,
                )
            else:
                retry_delay = compute_backoff_seconds(
                    payment.retry_count,
                    self.settings.payment_retry_base_seconds,
                )
                self._apply_transition(
                    session=session,
                    payment=payment,
                    event_type=PaymentEventType.ATTEMPT_FAILED,
                    payload=response.raw_payload,
                )
                self._apply_transition(
                    session=session,
                    payment=payment,
                    event_type=PaymentEventType.RETRY_SCHEDULED,
                    payload={
                        **response.raw_payload,
                        "next_retry_in_seconds": retry_delay,
                    },
                )
        else:
            payment.retry_count += 1
            payment.latest_error_code = response.error_code or "UNKNOWN_GATEWAY_OUTCOME"
            payment.latest_error_message = response.error_message or "Gateway outcome could not be confirmed"
            retry_delay = compute_backoff_seconds(
                payment.retry_count,
                self.settings.payment_retry_base_seconds,
            )
            self._apply_transition(
                session=session,
                payment=payment,
                event_type=PaymentEventType.RETRY_SCHEDULED,
                payload={
                    **response.raw_payload,
                    "next_retry_in_seconds": retry_delay,
                },
            )
            is_terminal = False
        if retry_delay is not None and not is_terminal:
            await self.outbox_service.enqueue(
                session=session,
                topic="payment.execute",
                payload={
                    "payment_id": payment.id,
                    "merchant_id": payment.merchant_id,
                    "attempt_number": payment.retry_count + 1,
                },
                delay_seconds=retry_delay,
            )

        await session.commit()
        await session.refresh(payment)
        return ExecutionOutcome(
            payment=payment,
            scheduled_retry=retry_delay is not None and not is_terminal,
            retry_delay_seconds=retry_delay,
        )

    def _apply_transition(
        self,
        *,
        session: AsyncSession,
        payment: PaymentRequest,
        event_type: PaymentEventType,
        payload: dict,
    ) -> None:
        current_state = PaymentState(payment.current_state)
        transition = self.state_machine.apply(current_state, event_type)
        payment.current_state = transition.next_state.value
        session.add(
            PaymentEvent(
                payment_id=payment.id,
                event_type=transition.event_type.value,
                previous_state=transition.previous_state.value,
                next_state=transition.next_state.value,
                event_payload=payload,
                occurred_at=utc_now(),
            )
        )

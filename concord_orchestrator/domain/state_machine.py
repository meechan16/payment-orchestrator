from dataclasses import dataclass

from concord_orchestrator.domain.enums import PaymentEventType, PaymentState


class InvalidStateTransitionError(ValueError):
    """Raised when a transition would violate payment invariants."""


@dataclass(frozen=True)
class TransitionResult:
    previous_state: PaymentState
    next_state: PaymentState
    event_type: PaymentEventType


class PaymentStateMachine:
    _TRANSITIONS: dict[tuple[PaymentState, PaymentEventType], PaymentState] = {
        (PaymentState.CREATED, PaymentEventType.PAYMENT_CREATED): PaymentState.CREATED,
        (PaymentState.CREATED, PaymentEventType.AUTHORIZATION_SUCCEEDED): PaymentState.AUTHORIZED,
        (PaymentState.CREATED, PaymentEventType.CAPTURE_SUCCEEDED): PaymentState.CAPTURED,
        (PaymentState.CREATED, PaymentEventType.ATTEMPT_FAILED): PaymentState.FAILED,
        (PaymentState.CREATED, PaymentEventType.RETRY_SCHEDULED): PaymentState.RETRYING,
        (PaymentState.AUTHORIZED, PaymentEventType.CAPTURE_SUCCEEDED): PaymentState.CAPTURED,
        (PaymentState.AUTHORIZED, PaymentEventType.ATTEMPT_FAILED): PaymentState.FAILED,
        (PaymentState.AUTHORIZED, PaymentEventType.RETRY_SCHEDULED): PaymentState.RETRYING,
        (PaymentState.FAILED, PaymentEventType.RETRY_SCHEDULED): PaymentState.RETRYING,
        (PaymentState.RETRYING, PaymentEventType.AUTHORIZATION_SUCCEEDED): PaymentState.AUTHORIZED,
        (PaymentState.RETRYING, PaymentEventType.CAPTURE_SUCCEEDED): PaymentState.CAPTURED,
        (PaymentState.RETRYING, PaymentEventType.ATTEMPT_FAILED): PaymentState.FAILED,
        (PaymentState.RETRYING, PaymentEventType.FAILED_PERMANENTLY): PaymentState.FAILED_FINAL,
        (PaymentState.FAILED, PaymentEventType.FAILED_PERMANENTLY): PaymentState.FAILED_FINAL,
        (PaymentState.AUTHORIZED, PaymentEventType.WEBHOOK_CONFIRMED): PaymentState.CAPTURED,
        (PaymentState.RETRYING, PaymentEventType.WEBHOOK_CONFIRMED): PaymentState.CAPTURED,
        (PaymentState.CREATED, PaymentEventType.WEBHOOK_CONFIRMED): PaymentState.CAPTURED,
    }

    def apply(self, current_state: PaymentState, event_type: PaymentEventType) -> TransitionResult:
        next_state = self._TRANSITIONS.get((current_state, event_type))
        if not next_state:
            raise InvalidStateTransitionError(
                f"Invalid transition from {current_state} using event {event_type}"
            )
        return TransitionResult(
            previous_state=current_state,
            next_state=next_state,
            event_type=event_type,
        )

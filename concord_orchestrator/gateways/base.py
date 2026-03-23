from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from concord_orchestrator.domain.enums import GatewayDecision


@dataclass(frozen=True)
class GatewayChargeRequest:
    payment_id: str
    merchant_id: str
    amount_minor: int
    currency: str
    capture: bool
    idempotency_key: str
    metadata: dict


@dataclass(frozen=True)
class GatewayChargeResponse:
    gateway_name: str
    decision: GatewayDecision
    gateway_reference: str | None
    raw_payload: dict
    error_code: str | None = None
    error_message: str | None = None


class GatewayAdapter(Protocol):
    gateway_name: str

    async def charge(self, request: GatewayChargeRequest) -> GatewayChargeResponse:
        ...

    async def fetch_status(self, gateway_payment_id: str) -> GatewayChargeResponse:
        ...

from __future__ import annotations

from concord_orchestrator.domain.enums import GatewayDecision
from concord_orchestrator.gateways.base import GatewayAdapter, GatewayChargeRequest, GatewayChargeResponse


class MockPrimaryGateway(GatewayAdapter):
    gateway_name = "mock-primary"

    async def charge(self, request: GatewayChargeRequest) -> GatewayChargeResponse:
        if request.amount_minor % 11 == 0:
            return GatewayChargeResponse(
                gateway_name=self.gateway_name,
                decision=GatewayDecision.UNKNOWN,
                gateway_reference=f"unk_{request.payment_id}",
                raw_payload={"status": "timeout_after_submit"},
                error_code="TIMEOUT",
                error_message="Gateway timed out after submit",
            )
        if request.amount_minor % 7 == 0:
            return GatewayChargeResponse(
                gateway_name=self.gateway_name,
                decision=GatewayDecision.FAIL,
                gateway_reference=None,
                raw_payload={"status": "declined"},
                error_code="DECLINED",
                error_message="Issuer declined",
            )
        decision = GatewayDecision.CAPTURE if request.capture else GatewayDecision.AUTHORIZE
        return GatewayChargeResponse(
            gateway_name=self.gateway_name,
            decision=decision,
            gateway_reference=f"pay_{request.payment_id}",
            raw_payload={"status": decision.value.lower()},
        )

    async def fetch_status(self, gateway_payment_id: str) -> GatewayChargeResponse:
        return GatewayChargeResponse(
            gateway_name=self.gateway_name,
            decision=GatewayDecision.CAPTURE,
            gateway_reference=gateway_payment_id,
            raw_payload={"status": "captured_via_status_lookup"},
        )


class MockSecondaryGateway(GatewayAdapter):
    gateway_name = "mock-secondary"

    async def charge(self, request: GatewayChargeRequest) -> GatewayChargeResponse:
        return GatewayChargeResponse(
            gateway_name=self.gateway_name,
            decision=GatewayDecision.CAPTURE if request.capture else GatewayDecision.AUTHORIZE,
            gateway_reference=f"sec_{request.payment_id}",
            raw_payload={"status": "processed"},
        )

    async def fetch_status(self, gateway_payment_id: str) -> GatewayChargeResponse:
        return GatewayChargeResponse(
            gateway_name=self.gateway_name,
            decision=GatewayDecision.CAPTURE,
            gateway_reference=gateway_payment_id,
            raw_payload={"status": "captured"},
        )

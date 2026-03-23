from concord_orchestrator.gateways.base import GatewayAdapter
from concord_orchestrator.gateways.mock_gateway import MockPrimaryGateway, MockSecondaryGateway


class GatewayRegistry:
    def __init__(self) -> None:
        adapters = [MockPrimaryGateway(), MockSecondaryGateway()]
        self._adapters: dict[str, GatewayAdapter] = {adapter.gateway_name: adapter for adapter in adapters}

    def get(self, gateway_name: str) -> GatewayAdapter:
        try:
            return self._adapters[gateway_name]
        except KeyError as exc:
            raise ValueError(f"Unsupported gateway {gateway_name}") from exc

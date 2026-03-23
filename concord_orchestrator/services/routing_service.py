from concord_orchestrator.db.models import Merchant


class RoutingService:
    def select_gateway(self, merchant: Merchant, amount_minor: int) -> str:
        weighted_overrides = merchant.routing_config.get("weighted_gateways", [])
        if weighted_overrides and amount_minor % 2 == 0:
            return weighted_overrides[0]["gateway"]
        return merchant.default_gateway

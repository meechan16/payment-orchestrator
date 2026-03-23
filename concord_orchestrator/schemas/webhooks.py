from pydantic import BaseModel, ConfigDict


class GatewayWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    event_id: str
    payment_reference: str
    status: str
    gateway_payment_id: str | None = None
    amount_minor: int | None = None

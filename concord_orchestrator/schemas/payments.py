from pydantic import BaseModel, ConfigDict, Field, constr


class PaymentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_reference: constr(min_length=3, max_length=128)
    amount_minor: int = Field(gt=0)
    currency: constr(min_length=3, max_length=3)
    capture: bool = Field(default=True)
    metadata: dict = Field(default_factory=dict)


class PaymentResponse(BaseModel):
    id: str
    merchant_id: str
    merchant_reference: str
    amount_minor: int
    currency: str
    state: str
    gateway: str | None
    retry_count: int
    latest_error_code: str | None
    latest_error_message: str | None


class PaymentExecutionMessage(BaseModel):
    payment_id: str
    merchant_id: str
    attempt_number: int

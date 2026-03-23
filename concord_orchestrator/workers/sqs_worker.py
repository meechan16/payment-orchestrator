from __future__ import annotations

import json

import boto3

from concord_orchestrator.core.config import get_settings
from concord_orchestrator.db.models import Merchant, PaymentRequest
from concord_orchestrator.db.session import SessionFactory
from concord_orchestrator.schemas.payments import PaymentExecutionMessage
from concord_orchestrator.services.execution_service import PaymentExecutionService
from concord_orchestrator.services.routing_service import RoutingService


class SQSPaymentWorker:
    def __init__(self) -> None:
        self.settings = get_settings()
        client_kwargs = {"region_name": self.settings.aws_region}
        if self.settings.aws_endpoint_url:
            client_kwargs["endpoint_url"] = self.settings.aws_endpoint_url
            client_kwargs["aws_access_key_id"] = "test"
            client_kwargs["aws_secret_access_key"] = "test"
        self.sqs_client = boto3.client("sqs", **client_kwargs)
        self.execution_service = PaymentExecutionService(self.settings)
        self.routing_service = RoutingService()

    async def poll_once(self) -> None:
        response = self.sqs_client.receive_message(
            QueueUrl=self.settings.payments_queue_url,
            MaxNumberOfMessages=5,
            WaitTimeSeconds=10,
            VisibilityTimeout=30,
        )
        messages = response.get("Messages", [])
        for message in messages:
            body = PaymentExecutionMessage.model_validate_json(message["Body"])
            async with SessionFactory() as session:
                payment = await session.get(PaymentRequest, body.payment_id)
                merchant = await session.get(Merchant, body.merchant_id)
                if not payment or not merchant:
                    self._delete_message(message["ReceiptHandle"])
                    continue
                selected_gateway = self.routing_service.select_gateway(merchant, payment.amount_minor)
                await self.execution_service.process_payment(
                    session=session,
                    payment=payment,
                    merchant_routing_gateway=selected_gateway,
                )
            self._delete_message(message["ReceiptHandle"])

    def send_payment_message(
        self,
        payment_id: str,
        merchant_id: str,
        attempt_number: int,
        delay_seconds: int = 0,
    ) -> None:
        self.sqs_client.send_message(
            QueueUrl=self.settings.payments_queue_url,
            MessageBody=json.dumps(
                {
                    "payment_id": payment_id,
                    "merchant_id": merchant_id,
                    "attempt_number": attempt_number,
                }
            ),
            DelaySeconds=delay_seconds,
        )

    def _delete_message(self, receipt_handle: str) -> None:
        self.sqs_client.delete_message(
            QueueUrl=self.settings.payments_queue_url,
            ReceiptHandle=receipt_handle,
        )

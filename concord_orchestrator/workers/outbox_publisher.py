from __future__ import annotations

import json

import boto3

from concord_orchestrator.core.config import get_settings
from concord_orchestrator.db.session import SessionFactory
from concord_orchestrator.services.outbox_service import OutboxService


class OutboxPublisherWorker:
    def __init__(self) -> None:
        self.settings = get_settings()
        client_kwargs = {"region_name": self.settings.aws_region}
        if self.settings.aws_endpoint_url:
            client_kwargs["endpoint_url"] = self.settings.aws_endpoint_url
            client_kwargs["aws_access_key_id"] = "test"
            client_kwargs["aws_secret_access_key"] = "test"
        self.sqs_client = boto3.client("sqs", **client_kwargs)
        self.outbox_service = OutboxService()

    async def publish_once(self) -> int:
        published_count = 0
        async with SessionFactory() as session:
            messages = await self.outbox_service.get_publishable_messages(
                session=session,
                topic="payment.execute",
            )
            for message in messages:
                payload = message.payload
                self.sqs_client.send_message(
                    QueueUrl=self.settings.payments_queue_url,
                    MessageBody=json.dumps(payload),
                )
                await self.outbox_service.mark_published(session=session, message=message)
                published_count += 1
            await session.commit()
        return published_count

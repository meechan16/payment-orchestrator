from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from concord_orchestrator.core.time import utc_now
from concord_orchestrator.db.models import OutboxMessage


class OutboxService:
    async def enqueue(
        self,
        *,
        session: AsyncSession,
        topic: str,
        payload: dict,
        delay_seconds: int = 0,
    ) -> OutboxMessage:
        current_time = utc_now()
        message = OutboxMessage(
            topic=topic,
            payload=payload,
            available_at=current_time + timedelta(seconds=delay_seconds),
            created_at=current_time,
        )
        session.add(message)
        return message

    async def get_publishable_messages(
        self,
        *,
        session: AsyncSession,
        topic: str,
        limit: int = 50,
    ) -> list[OutboxMessage]:
        current_time = utc_now()
        result = await session.scalars(
            select(OutboxMessage)
            .where(
                OutboxMessage.topic == topic,
                OutboxMessage.published_at.is_(None),
                OutboxMessage.available_at <= current_time,
            )
            .order_by(OutboxMessage.created_at.asc())
            .limit(limit)
        )
        return list(result)

    async def mark_published(
        self,
        *,
        session: AsyncSession,
        message: OutboxMessage,
    ) -> None:
        message.published_at = utc_now()

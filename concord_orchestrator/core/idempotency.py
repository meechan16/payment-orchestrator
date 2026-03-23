from __future__ import annotations

import hashlib
from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from concord_orchestrator.core.config import Settings
from concord_orchestrator.db.models import IdempotencyRecord


@dataclass(frozen=True)
class IdempotencyReservation:
    reserved: bool
    existing_payment_id: str | None = None


class IdempotencyService:
    def __init__(self, redis_client: Redis, settings: Settings) -> None:
        self.redis_client = redis_client
        self.settings = settings

    @staticmethod
    def build_scope_key(merchant_id: str, idempotency_key: str) -> str:
        return hashlib.sha256(f"{merchant_id}:{idempotency_key}".encode("utf-8")).hexdigest()

    async def reserve(
        self,
        *,
        session: AsyncSession,
        merchant_id: str,
        idempotency_key: str,
        request_hash: str,
    ) -> IdempotencyReservation:
        scope_key = self.build_scope_key(merchant_id, idempotency_key)
        redis_key = f"idempotency:{scope_key}"

        redis_reserved = await self.redis_client.set(
            redis_key,
            request_hash,
            ex=self.settings.idempotency_lock_ttl_seconds,
            nx=True,
        )
        if redis_reserved:
            return IdempotencyReservation(reserved=True)

        existing = await session.scalar(
            select(IdempotencyRecord).where(IdempotencyRecord.scope_key == scope_key)
        )
        if existing:
            return IdempotencyReservation(reserved=False, existing_payment_id=existing.payment_id)
        return IdempotencyReservation(reserved=True)

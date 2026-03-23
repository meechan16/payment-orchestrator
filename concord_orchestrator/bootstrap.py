from __future__ import annotations

import asyncio
import hashlib

from sqlalchemy import select

from concord_orchestrator.core.time import utc_now
from concord_orchestrator.db.base import Base
from concord_orchestrator.db.models import Merchant, MerchantApiKey
from concord_orchestrator.db.session import SessionFactory, engine


async def bootstrap() -> None:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with SessionFactory() as session:
        existing_merchant = await session.scalar(select(Merchant).where(Merchant.name == "Demo Merchant"))
        if existing_merchant:
            print(f"merchant_id={existing_merchant.id}")
            print("api_key=demo_live_key_123")
            return

        merchant = Merchant(
            name="Demo Merchant",
            default_gateway="mock-primary",
            routing_config={"weighted_gateways": [{"gateway": "mock-secondary", "weight": 20}]},
            created_at=utc_now(),
        )
        session.add(merchant)
        await session.flush()

        api_key = "demo_live_key_123"
        session.add(
            MerchantApiKey(
                merchant_id=merchant.id,
                key_hash=hashlib.sha256(api_key.encode("utf-8")).hexdigest(),
                status="ACTIVE",
                created_at=utc_now(),
            )
        )
        await session.commit()
        print(f"merchant_id={merchant.id}")
        print(f"api_key={api_key}")


if __name__ == "__main__":
    asyncio.run(bootstrap())

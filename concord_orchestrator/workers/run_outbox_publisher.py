from __future__ import annotations

import asyncio

from concord_orchestrator.workers.outbox_publisher import OutboxPublisherWorker


async def main() -> None:
    worker = OutboxPublisherWorker()
    while True:
        await worker.publish_once()
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())

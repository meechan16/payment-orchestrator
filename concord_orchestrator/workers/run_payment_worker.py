from __future__ import annotations

import asyncio

from concord_orchestrator.workers.sqs_worker import SQSPaymentWorker


async def main() -> None:
    worker = SQSPaymentWorker()
    while True:
        await worker.poll_once()
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())

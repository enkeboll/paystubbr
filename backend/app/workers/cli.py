from __future__ import annotations

import argparse
import asyncio
import logging

from app.workers.tasks import procrastinate_app


async def _run_worker(queues: list[str], concurrency: int) -> None:
    async with procrastinate_app.open_async():
        try:
            await procrastinate_app.schema_manager.apply_schema_async()
        except Exception:
            # Schema already applied
            pass
        await procrastinate_app.run_worker_async(queues=queues, concurrency=concurrency)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Paystubr PostgreSQL Procrastinate Worker")
    parser.add_argument("--queues", default="default", help="Comma-separated queue names")
    parser.add_argument("--concurrency", type=int, default=2, help="Async concurrency limit")
    args = parser.parse_args()
    queue_list = [q.strip() for q in args.queues.split(",") if q.strip()]
    asyncio.run(_run_worker(queue_list, args.concurrency))


if __name__ == "__main__":
    main()

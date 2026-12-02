from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any

import psycopg

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class EventBroker:
    """
    Pub/Sub broker backed by PostgreSQL LISTEN/NOTIFY in production (zero Redis container needed)
    with automatic in-process queue fanout for local subscribers and SQLite test runs.
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)
        self._pg_listener_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        settings = get_settings()
        if not settings.database_url.startswith("postgresql"):
            return
        if self._pg_listener_task is None or self._pg_listener_task.done():
            self._pg_listener_task = asyncio.create_task(self._listen_postgres())

    async def stop(self) -> None:
        if self._pg_listener_task and not self._pg_listener_task.done():
            self._pg_listener_task.cancel()
            try:
                await self._pg_listener_task
            except asyncio.CancelledError:
                pass

    async def _listen_postgres(self) -> None:
        dsn = get_settings().procrastinate_database_url
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
                    await conn.execute("LISTEN paystubr_events")
                    async for notify in conn.notifies():
                        try:
                            envelope = json.loads(notify.payload)
                            channel = envelope.get("channel", "")
                            payload = envelope.get("payload", {})
                            self._dispatch_local(channel, payload)
                        except Exception:
                            logger.exception("Failed to parse LISTEN/NOTIFY payload")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Postgres LISTEN loop transient error (%s); retrying in 3s", exc)
                await asyncio.sleep(3)

    def _dispatch_local(self, channel: str, payload: dict[str, Any]) -> None:
        for q in list(self._subscribers.get(channel, ())):
            if not q.full():
                q.put_nowait(payload)

    async def publish(self, channel: str, payload: dict[str, Any]) -> None:
        settings = get_settings()
        if settings.database_url.startswith("postgresql") and self._pg_listener_task is not None:
            envelope = json.dumps({"channel": channel, "payload": payload})
            try:
                async with await psycopg.AsyncConnection.connect(
                    settings.procrastinate_database_url, autocommit=True
                ) as conn:
                    await conn.execute("SELECT pg_notify('paystubr_events', %s)", (envelope,))
                return
            except Exception:
                logger.debug("Falling back to in-process dispatch for channel %s", channel)
        self._dispatch_local(channel, payload)

    async def subscribe(self, channel: str) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._subscribers[channel].add(queue)
        try:
            while True:
                item = await queue.get()
                yield item
        finally:
            self._subscribers[channel].discard(queue)


event_broker = EventBroker()

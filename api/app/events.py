"""One LISTEN connection to PostgreSQL, fanned out to every open browser (Server-Sent Events)."""
import asyncio
import json
import psycopg
from .db import DATABASE_URL


class Broadcaster:
    def __init__(self) -> None:
        self.queues: set[asyncio.Queue] = set()
        self.task: asyncio.Task | None = None

    async def _listen(self) -> None:
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
                    await conn.execute('LISTEN sim_events')
                    async for n in conn.notifies():
                        self.publish(n.payload)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(2)   # database restarting: reconnect

    def publish(self, payload: str) -> None:
        for q in list(self.queues):
            if q.qsize() < 1000:
                q.put_nowait(payload)

    def start(self) -> None:
        self.task = asyncio.create_task(self._listen())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()

    async def stream(self, heartbeat: float = 15.0):
        q: asyncio.Queue = asyncio.Queue()
        self.queues.add(q)
        try:
            yield 'retry: 3000\n\n'
            while True:
                try:
                    payload = await asyncio.wait_for(q.get(), timeout=heartbeat)
                    yield f'event: sim\ndata: {payload}\n\n'
                except asyncio.TimeoutError:
                    yield ': keep-alive\n\n'
        finally:
            self.queues.discard(q)


broadcaster = Broadcaster()


def sse(event: str, data: dict) -> str:
    return f'event: {event}\ndata: {json.dumps(data)}\n\n'

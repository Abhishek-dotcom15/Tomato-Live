"""Vercel Queues carries wakeups. The authoritative jobs are in Neon."""
import asyncio
import logging
import math
import threading
import time

from vercel.queue import send

from . import dispatch, neon

TOPIC = "tomato-dispatch"
log = logging.getLogger(__name__)
_checked = {}
_guard = threading.Lock()


async def signal(order_id, reason, delay=0):
    # An order ID is the only payload. Never put a JWT or location in the queue.
    await send(TOPIC, {"order_id": order_id}, delay=delay,
               idempotency_key=f"{order_id}-{reason}")


def step(order_id):
    # One invocation can both expire an offer and immediately attempt the next.
    with neon.connection() as db:
        for _ in range(2):
            processed = dispatch.process_one(db, order_id=order_id)
            job = db.execute("""SELECT j.id, j.due, j.kind, o.stage_since FROM jobs j
                                JOIN orders o ON o.id=j.order_id WHERE j.order_id=?
                                ORDER BY j.due LIMIT 1""", (order_id,)).fetchone()
            if not processed or job is None or job["due"] > time.time():
                break
        return job


async def consume(order_id):
    job = await asyncio.to_thread(step, order_id)
    if job is None:
        # Already accepted or cancelled. A delayed delivery can safely finish.
        return
    now = time.time()
    if job["kind"] == "dispatch" and now - job["stage_since"] > 1800:
        # Abandoned demo sessions should not keep a queue running indefinitely.
        # A returning rider can still wake this durable job via their inbox.
        return
    delay = max(1, math.ceil(job["due"] - now))
    # Include the scheduled second for retries of a skipped, still-locked job.
    await signal(order_id, f"job-{job['id']}-{int(now) + delay}", delay)


def should_check(scope):
    """Avoid all riders trying to repair the same delayed job concurrently."""
    with _guard:
        now = time.monotonic()
        if now < _checked.get(scope, 0):
            return False
        if len(_checked) >= 4096:
            _checked.clear()
        _checked[scope] = now + 1
        return True


def delayed_jobs(db, scope):
    return db.execute("""SELECT j.order_id, j.id FROM jobs j JOIN orders o ON o.id=j.order_id
                        WHERE o.scope=? AND j.due<? ORDER BY j.due LIMIT 8""",
                      (scope, time.time() - 2)).fetchall()


async def recover(rows):
    # A publication failure after the READY commit must not strand an order.
    # Dedupe repeated observations from the same fleet in five-second windows.
    async def retry(row):
        try:
            await signal(row["order_id"], f"recover-{row['id']}-{int(time.time())//5}")
        except Exception:
            log.warning("Queue recovery publication failed. Will retry on a later rider poll.")
    await asyncio.gather(*(retry(row) for row in rows))

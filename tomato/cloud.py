"""Vercel Queues carries wakeups. The authoritative jobs are in Neon."""
import asyncio
import logging
import math
import threading
import time

from vercel.queue import send

from . import dispatch, neon

TOPIC = "tomato-dispatch"
DISPATCH_WINDOW = 1800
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
    if job["kind"] == "dispatch" and now - job["stage_since"] > DISPATCH_WINDOW:
        # Abandoned demo sessions should not keep a queue running indefinitely.
        # A returning rider can still wake this durable job via their inbox.
        return
    delay = max(1, math.ceil(job["due"] - now))
    # Include the scheduled second for retries of a skipped, still-locked job.
    await signal(order_id, f"job-{job['id']}-{int(now) + delay}", delay)


def queue_health(db, now):
    """Separate idle fleets from overdue work while preserving total lag."""
    # A job already stuck before the retry window ended must stay visible.
    # Any fresh rider in the same fleet puts its jobs back in the active count.
    oldest, active, dormant = db.execute("""
        WITH backlog AS (
            SELECT j.due, (
                j.kind='dispatch' AND o.status='READY' AND o.rider_id IS NULL
                AND o.no_rider=1 AND j.due > o.stage_since + ?
                AND NOT EXISTS (
                    SELECT 1 FROM actors a JOIN locations l ON l.rider_id=a.id
                    WHERE a.scope=o.scope AND a.role='rider' AND l.seen>?
                )
            ) AS dormant
            FROM jobs j JOIN orders o ON o.id=j.order_id WHERE j.due<=?
        )
        SELECT min(due), min(due) FILTER (WHERE NOT dormant),
               count(*) FILTER (WHERE dormant) FROM backlog
    """, (DISPATCH_WINDOW, now - dispatch.FRESH_SECONDS, now)).fetchone()
    return {
        "oldest_due_seconds": round(now - oldest, 2) if oldest is not None else 0,
        "active_oldest_due_seconds": round(now - active, 2) if active is not None else 0,
        "dormant_dispatch_jobs": dormant,
    }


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

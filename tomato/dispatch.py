"""Durable dispatch and offer expiry.

SQLite admits a single writer. PostgreSQL writers lock pickup, order and
rider in that order. A queue item and its effects commit together, so a worker
crash needs neither a lease timeout nor a compensating transaction.
"""

import logging
import math
import os
import threading
import time

from .db import connect, distance, emit, fail, uid, write

logger = logging.getLogger(__name__)
OFFER_SECONDS = 30
FRESH_SECONDS = 60
RADIUS = float(os.getenv("DISPATCH_RADIUS_M", "5000"))
SURGE = os.getenv("SURGE_ENABLED", "true").lower() in {"true", "yes", "1", "on"}
BATCH = os.getenv("BATCH_ENABLED", "true").lower() in {"true", "yes", "1", "on"}
if not math.isfinite(RADIUS) or RADIUS <= 0:
    raise ValueError("DISPATCH_RADIUS_M must be a positive number")


def lock_order(db, order_id):
    """Serialize a pickup's surge and route changes before locking individual orders.

    The pickup never changes. NO KEY UPDATE still permits foreign-key references
    from other transactions, including the location stream's event inserts.
    """
    if getattr(db, "postgres", False):
        db.execute("""
            SELECT a.id FROM actors a JOIN orders o ON o.restaurant_id=a.id
            WHERE o.id=? FOR NO KEY UPDATE OF a
        """, (order_id,))
        db.execute("SELECT id FROM orders WHERE id=? FOR NO KEY UPDATE", (order_id,))


def lock_rider(db, rider_id):
    """One transaction-scoped rider lock across pickups, pings and API replicas."""
    if getattr(db, "postgres", False):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 2))", (rider_id,))


def _lock_holder(db, order_id):
    # The order lock keeps the holder stable until this transaction ends.
    if getattr(db, "postgres", False):
        owner = db.execute("SELECT rider_id FROM slots WHERE order_id=?", (order_id,)).fetchone()
        if owner:
            lock_rider(db, owner["rider_id"])


def _bounds(lat, lng, meters):
    """Outer rectangle. Exact distance below removes corners and handles wrap."""
    arc = meters / 6_371_000
    dy = math.degrees(arc)
    # A search crossing a pole or the date line can span both ends of the index.
    if abs(lat) + dy < 90:
        dx = math.degrees(math.asin(min(1, math.sin(arc) / math.cos(math.radians(lat)))))
        if abs(lng) + dx < 180:
            return lat - dy, lat + dy, lng - dx, lng + dx
    return lat - dy, lat + dy, -180, 180


def _candidates(db, order, now):
    lat, lng = order["pickup_lat"], order["pickup_lng"]
    ceiling = RADIUS * (2 if SURGE else 1)
    # Begin with the spatial index. For each rider keep one deterministic free
    # slot, but count every free slot when measuring supply around the pickup.
    bounds = _bounds(lat, lng, ceiling)
    if getattr(db, "postgres", False):
        south, north, west, east = bounds
        bounds = west, south, east, north
        source = "locations l"
        spatial = "point(l.lng,l.lat) <@ box(point(?,?),point(?,?))"
    else:
        source = "geo g CROSS JOIN locations l ON l.pk=g.pk"
        spatial = "g.max_lat>=? AND g.min_lat<=? AND g.max_lng>=? AND g.min_lng<=?"
    riders = db.execute(f"""
        SELECT * FROM (
            SELECT l.rider_id, min(s.slot_no) AS slot, count(*) AS supply,
                   distance(l.lat,l.lng,?,?) AS meters
            FROM {source}
            JOIN actors a ON a.id=l.rider_id
            JOIN slots s ON s.rider_id=l.rider_id
            WHERE {spatial}
              AND a.scope=? AND a.role='rider' AND s.state='FREE' AND l.seen>?
            GROUP BY l.rider_id,l.lat,l.lng
        ) nearby WHERE meters<=?
    """, (lat, lng, *bounds, order["scope"], now - FRESH_SECONDS, ceiling)).fetchall()

    surge = SURGE and bool(order["surge"])
    if SURGE and not surge:
        # Count orders still waiting for offers at this pickup. Keep a surge
        # decision for that wave so its final order can still reach riders.
        waiting = """
            WHERE restaurant_id=? AND scope=? AND status='READY' AND rider_id IS NULL
              AND NOT EXISTS (SELECT 1 FROM offers WHERE order_id=orders.id AND status='PENDING')
        """
        pickup = (order["restaurant_id"], order["scope"])
        demand = db.execute("SELECT count(*) AS demand FROM orders " + waiting, pickup).fetchone()["demand"]
        local_slots = sum(r["supply"] for r in riders if r["meters"] <= RADIUS)
        if demand >= 2 and demand > local_slots:
            surge = True
            db.execute("UPDATE orders SET surge=1 " + waiting, pickup)

    # Try every eligible rider once before starting the next pass. A brief
    # cooldown prevents instantly returning the same rider's expired offer.
    history = db.execute("""
        SELECT rider_id, count(*) AS attempts, max(expires) AS last_expiry FROM offers
        WHERE order_id=? AND status='EXPIRED' GROUP BY rider_id
    """, (order["id"],))
    attempts = {row["rider_id"]: (row["attempts"], row["last_expiry"]) for row in history}
    eligible = []
    for row in riders:
        if not surge and row["meters"] > RADIUS:
            continue
        count, last = attempts.get(row["rider_id"], (0, 0))
        if count and now - last < 2:
            continue
        eligible.append((count, row["meters"], row["rider_id"], row["slot"]))
    return min(eligible, default=None), surge


def _dispatch(db, order_id, now):
    order = db.execute("""
        SELECT o.*, r.lat AS pickup_lat, r.lng AS pickup_lng
        FROM orders o JOIN actors r ON r.id=o.restaurant_id AND r.scope=o.scope
        WHERE o.id=? AND o.status='READY' AND o.paid=1 AND o.rider_id IS NULL
          AND NOT EXISTS (SELECT 1 FROM offers WHERE order_id=o.id AND status='PENDING')
    """, (order_id,)).fetchone()
    if order is None:
        return
    choice, surge = _candidates(db, order, now)
    if choice is None:
        if not order["no_rider"]:
            db.execute("UPDATE orders SET no_rider=1 WHERE id=?", (order_id,))
            emit(db, order_id, "waiting")
        # Persistent, bounded polling also covers a ping or release during restart.
        delay = min(3, 0.5 + max(0, now - order["stage_since"]) / 10)
        db.execute("INSERT INTO jobs(kind,order_id,due) VALUES('dispatch',?,?)",
                   (order_id, now + delay))
        return

    _, meters, rider, slot = choice
    if getattr(db, "postgres", False):
        lock_rider(db, rider)
        # Another pickup may have taken the slot since the nearest lookup.
        # Recheck availability and range under the rider lock. If the position
        # changed, rank candidates again in a fresh transaction. Taking a
        # second rider lock here could cause a cycle with another worker.
        now = time.time()
        current = db.execute("""
            SELECT s.slot_no, distance(l.lat,l.lng,?,?) AS meters
            FROM slots s JOIN locations l ON l.rider_id=s.rider_id
            WHERE s.rider_id=? AND s.state='FREE' AND l.seen>?
            ORDER BY s.slot_no LIMIT 1 FOR UPDATE OF s
        """, (order["pickup_lat"], order["pickup_lng"], rider, now - FRESH_SECONDS)).fetchone()
        if current is None or current["meters"] != meters:
            db.execute("INSERT INTO jobs(kind,order_id,due) VALUES('dispatch',?,?)",
                       (order_id, now + 0.1))
            return
        slot = current["slot_no"]
    offer = uid()
    expires = now + OFFER_SECONDS
    db.execute("""
        INSERT INTO offers(id,order_id,rider_id,issued,expires,status,surge)
        VALUES(?,?,?,?,?,'PENDING',?)
    """, (offer, order_id, rider, now, expires, int(surge)))
    changed = db.execute("""
        UPDATE slots SET state='RESERVED',order_id=?,offer_id=?
        WHERE rider_id=? AND slot_no=? AND state='FREE'
    """, (order_id, offer, rider, slot)).rowcount
    if changed != 1:
        raise RuntimeError("Missing free slot during dispatch")
    db.execute("UPDATE orders SET no_rider=0,surge=? WHERE id=?", (int(surge), order_id))
    db.execute("INSERT INTO jobs(kind,order_id,offer_id,due) VALUES('expire',?,?,?)",
               (order_id, offer, expires))
    emit(db, order_id, "offer")


def _expire(db, job, now):
    order, offer = job["order_id"], job["offer_id"]
    _lock_holder(db, order)
    changed = db.execute("""
        UPDATE offers SET status='EXPIRED'
        WHERE id=? AND order_id=? AND status='PENDING' AND expires<=?
    """, (offer, order, now)).rowcount
    if not changed:
        return
    db.execute("""
        UPDATE slots SET state='FREE',order_id=NULL,offer_id=NULL
        WHERE offer_id=? AND order_id=? AND state='RESERVED'
    """, (offer, order))
    db.execute("INSERT INTO jobs(kind,order_id,due) VALUES('dispatch',?,?) ON CONFLICT DO NOTHING",
               (order, now))
    emit(db, order, "expired")


def _postgres_job(db, now, order_id):
    # Never take a job lock before the order. A cancellation or acceptance
    # already holding that order may itself need to remove the same job.
    scope = "AND j.order_id=?" if order_id is not None else ""
    # A targeted delivery has no alternate pickup to claim. Wait briefly on
    # its lock instead of paying a full queue retry on every collision.
    skip = "SKIP LOCKED" if order_id is None else ""
    args = (now, order_id) if order_id is not None else (now,)
    pickup = db.execute(f"""
        SELECT a.id FROM jobs j
        JOIN orders o ON o.id=j.order_id JOIN actors a ON a.id=o.restaurant_id
        WHERE j.due<=? {scope} ORDER BY j.due,j.id LIMIT 1
        FOR NO KEY UPDATE OF a {skip}
    """, args).fetchone()
    if pickup is None:
        return None
    return db.execute(f"""
        SELECT j.* FROM jobs j JOIN orders o ON o.id=j.order_id
        WHERE o.restaurant_id=? AND j.due<=? {scope} ORDER BY j.due,j.id LIMIT 1
        FOR NO KEY UPDATE OF o {skip}
    """, (pickup["id"], *args)).fetchone()


def process_one(db, *, order_id=None) -> bool:
    """Consume one due item, optionally scoped to a tagged queue wakeup."""
    pg = getattr(db, "postgres", False)
    if not pg:
        scope = "AND order_id=?" if order_id is not None else ""
        args = (order_id,) if order_id is not None else ()
        if not db.execute(f"SELECT 1 FROM jobs WHERE due<=? {scope} LIMIT 1",
                          (time.time(), *args)).fetchone():
            return False
    with write(db):
        now = time.time()
        if pg:
            job = _postgres_job(db, now, order_id)
            now = time.time()
        else:
            job = db.execute(f"SELECT * FROM jobs WHERE due<=? {scope} ORDER BY due,id LIMIT 1",
                             (now, *args)).fetchone()
        if job is None:
            return False
        db.execute("DELETE FROM jobs WHERE id=?", (job["id"],))
        if job["kind"] == "dispatch":
            _dispatch(db, job["order_id"], now)
        elif job["kind"] == "expire":
            _expire(db, job, now)
        else:
            raise RuntimeError("Unknown queue item")
    return True


def run(stop: threading.Event) -> None:
    db = connect()
    try:
        while not stop.is_set():
            try:
                if not process_one(db):
                    stop.wait(0.05)
            except Exception:
                logger.exception("Worker transaction rolled back. Retrying.")
                stop.wait(0.5)
    finally:
        db.close()


def _pair(db, order, now):
    """Return an eligible first order and delivery sequence for a shared pickup."""
    partners = db.execute("""
        SELECT p.*, a.lat AS pickup_lat, a.lng AS pickup_lng
        FROM orders p JOIN actors a ON a.id=p.restaurant_id
        WHERE p.rider_id=? AND p.restaurant_id=? AND p.scope=? AND p.status='READY'
          AND p.route_id IS NOT NULL AND p.stop_no=1
          AND NOT EXISTS (SELECT 1 FROM orders b WHERE b.route_id=p.route_id AND b.id<>p.id)
        ORDER BY p.created,p.id
    """, (order["rider_id"], order["restaurant_id"], order["scope"]))
    for partner in partners:
        between = distance(partner["lat"], partner["lng"], order["lat"], order["lng"])
        if between > 1000:
            continue
        pickup = partner["pickup_lat"], partner["pickup_lng"]
        direct_old = distance(*pickup, partner["lat"], partner["lng"])
        direct_new = distance(*pickup, order["lat"], order["lng"])
        to_pickup = distance(order["rider_lat"], order["rider_lng"], *pickup)
        depart_at = now + to_pickup / 5 + 60
        # The shorter of the two first legs minimizes total travel. Test both
        # sequences because a time promise may rule out the shorter route.
        alternatives = [(direct_old, 1, partner, order, direct_new),
                        (direct_new, 2, order, partner, direct_old)]
        for first_leg, partner_stop, first, second, direct_second in sorted(alternatives):
            if first_leg + between - direct_second > 750:
                continue
            if (depart_at + first_leg / 5 <= first["promised_at"]
                    and depart_at + (first_leg + between) / 5 <= second["promised_at"]):
                return partner, partner_stop
    return None


def accept(db, rider_id, offer_id):
    """Caller owns the write transaction and emits the accepted order's event."""
    if getattr(db, "postgres", False):
        offer = db.execute("SELECT order_id,rider_id FROM offers WHERE id=?", (offer_id,)).fetchone()
        if offer is None:
            fail(404, "OFFER_NOT_FOUND", "Offer not found.")
        if offer["rider_id"] != rider_id:
            fail(403, "WRONG_RIDER", "Offer belongs to another rider.")
        lock_order(db, offer["order_id"])
        lock_rider(db, rider_id)
    order = db.execute("""
        SELECT o.*, f.status AS offer_state, f.expires, f.rider_id AS recipient,
               l.seen, l.lat AS rider_lat, l.lng AS rider_lng
        FROM offers f JOIN orders o ON f.order_id=o.id
        JOIN actors a ON a.id=f.rider_id AND o.scope=a.scope
        LEFT JOIN locations l ON l.rider_id=f.rider_id
        WHERE f.id=?
    """, (offer_id,)).fetchone()
    if order is None:
        fail(404, "OFFER_NOT_FOUND", "Offer not found.")
    if order["recipient"] != rider_id:
        fail(403, "WRONG_RIDER", "Offer belongs to another rider.")
    # Check wall time inside the locked transaction. A delayed expiry job or
    # a request queued behind a writer must never extend the deadline.
    now = time.time()
    if order["offer_state"] == "EXPIRED" or now >= order["expires"]:
        fail(409, "OFFER_EXPIRED", "The acceptance window has closed.")
    if order["offer_state"] != "PENDING" or order["status"] != "READY" or order["rider_id"]:
        fail(409, "OFFER_CLOSED", "Offer is no longer open.")
    if order["seen"] is None or now - order["seen"] >= FRESH_SECONDS:
        fail(409, "RIDER_OFFLINE", "A fresh location ping is required.")
    order_id = order["id"]
    changed = db.execute("""
        UPDATE slots SET state='OCCUPIED'
        WHERE rider_id=? AND order_id=? AND offer_id=? AND state='RESERVED'
    """, (rider_id, order_id, offer_id)).rowcount
    if changed != 1:
        fail(409, "RESERVATION_LOST", "The matching capacity reservation is missing.")
    db.execute("UPDATE offers SET status='ACCEPTED' WHERE id=?", (offer_id,))
    db.execute("INSERT INTO assignments(order_id,rider_id,offer_id,accepted) VALUES(?,?,?,?)",
               (order_id, rider_id, offer_id, now))
    db.execute("DELETE FROM jobs WHERE order_id=?", (order_id,))
    pairing = _pair(db, {**dict(order), "rider_id": rider_id}, now) if BATCH else None
    if pairing:
        partner, partner_stop = pairing
        route, stop = partner["route_id"], 3 - partner_stop
        db.execute("UPDATE orders SET stop_no=? WHERE id=?", (partner_stop, partner["id"]))
    else:
        route, stop = uid(), 1
    db.execute("UPDATE orders SET rider_id=?,route_id=?,stop_no=? WHERE id=?",
               (rider_id, route, stop, order_id))
    if pairing:
        emit(db, partner["id"], "route")
    return order_id


def release(db, order_id):
    """Order has just reached a terminal state in the caller's transaction."""
    _lock_holder(db, order_id)
    db.execute("DELETE FROM jobs WHERE order_id=?", (order_id,))
    db.execute("UPDATE offers SET status='CANCELLED' WHERE order_id=? AND status='PENDING'",
               (order_id,))
    db.execute("UPDATE slots SET state='FREE',order_id=NULL,offer_id=NULL WHERE order_id=?",
               (order_id,))
    db.execute("UPDATE assignments SET completed=? WHERE order_id=? AND completed IS NULL",
               (time.time(), order_id))
    partner = db.execute("""
        SELECT b.id FROM orders a JOIN orders b ON a.route_id=b.route_id
        WHERE a.id=? AND b.id<>a.id AND b.status IN ('READY','PICKED_UP')
    """, (order_id,)).fetchone()
    if partner:
        db.execute("UPDATE orders SET stop_no=1 WHERE id=?", (partner["id"],))
        emit(db, partner["id"], "route")

"""State machine, payment gating and resource scoping. Mutations run under write()."""
import hashlib
import json
import time

from . import dispatch
from .auth import issue, require
from .db import emit, fail, uid

MENU = {"meal": 12900, "side": 4900, "drink": 2900}
NEXT = {"PLACED": "ACCEPTED", "ACCEPTED": "READY", "READY": "PICKED_UP", "PICKED_UP": "DELIVERED"}


def seed(db, body):
    scope = uid()
    result = {}
    actors, slots = [], []
    for role in ("restaurant", "customer", "rider"):
        count = getattr(body, role + "s")
        result[role + "s"] = group = []
        for _ in range(count):
            subject = uid()
            capacity = body.rider_capacity if role == "rider" else 0
            actors.append((subject, scope, role, capacity, body.near.lat, body.near.lng))
            entry = dict(id=subject, token=issue(subject, role, scope))
            if capacity:
                entry.update(capacity=capacity)
                slots.extend((subject, n+1) for n in range(capacity))
            group.append(entry)
    if actors:
        db.executemany("INSERT INTO actors VALUES (?,?,?,?,?,?)", actors)
    if slots:
        db.executemany("INSERT INTO slots(rider_id,slot_no) VALUES (?,?)", slots)
    return result


def authorized(db, user, order_id):
    order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if order is None or (user["role"] != "admin" and
                         (user["scope"] != order["scope"] or
                          user["sub"] != order[user["role"] + "_id"])):
        fail(404, "NOT_FOUND", "Order not found.")
    return order


def create(db, user, body, key):
    require(user, "customer")
    if not key or not key.strip() or len(key) > 128:
        fail(400, "KEY_REQUIRED", "Supply a nonempty Idempotency-Key of up to 128 characters.")
    fingerprint = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    if getattr(db, "postgres", False):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?,1))", (user["sub"] + ":" + key,))
    previous = db.execute("""SELECT id,fingerprint FROM orders WHERE customer_id=? AND idem=?""",
                          (user["sub"], key)).fetchone()
    if previous:
        if previous["fingerprint"] != fingerprint:
            fail(409, "KEY_REUSED", "This key already identifies a different order.")
        saved = db.execute("SELECT body FROM events WHERE order_id=? ORDER BY id LIMIT 1",
                           (previous["id"],)).fetchone()
        return json.loads(saved[0])
    restaurant = db.execute("SELECT id FROM actors WHERE role='restaurant' AND scope=? AND id=?",
                            (user["scope"], body.restaurant_id)).fetchone()
    if not restaurant:
        fail(404, "NOT_FOUND", "Unknown restaurant in this demo.")
    customer = db.execute("SELECT lat,lng FROM actors WHERE id=? AND scope=?",
                          (user["sub"], user["scope"])).fetchone()
    if not customer:
        fail(401, "INVALID_TOKEN", "Customer account no longer exists.")
    lat, lng = (body.dropoff.lat, body.dropoff.lng) if body.dropoff else tuple(customer)
    items = [item.model_dump() for item in body.items]
    total = sum(MENU[i.sku] * i.quantity for i in body.items)
    now, order_id = time.time(), uid()
    db.execute("""INSERT INTO orders(id,scope,customer_id,restaurant_id,total,items,lat,lng,created,
                  stage_since,promised_at,status,idem,fingerprint)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,'PLACED',?,?)""",
               (order_id,user["scope"],user["sub"],body.restaurant_id,total,json.dumps(items),
                lat,lng,now,now,now+1800,key,fingerprint))
    return emit(db, order_id, "status")


def pay(db, body):
    order_id = body.data.order_id
    lock = " FOR NO KEY UPDATE" if getattr(db, "postgres", False) else ""
    order = db.execute("SELECT * FROM orders WHERE id=?" + lock, (order_id,)).fetchone()
    if not order:
        fail(404, "NOT_FOUND", "Order not found.")
    if body.data.amount != order["total"]:
        fail(409, "AMOUNT_MISMATCH", "Payment amount must equal the order total.")
    if order["paid"] or order["status"] != "PLACED":
        fail(409, "PAYMENT_CONFLICT", "Order is already paid or closed.")
    inserted = db.execute("INSERT INTO payments VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                          (body.id, order_id, body.data.amount, time.time())).rowcount
    if not inserted:
        fail(409, "EVENT_REPLAY", "Payment event already used.")
    db.execute("UPDATE orders SET paid=1 WHERE id=?", (order_id,))
    emit(db, order_id, "payment")
    return {"id": body.id, "order_id": order_id, "paid": True}


def transition(db, user, order_id, target):
    # Acceptance and preparation only affect this order. The later stages
    # can change route partners, so they also take the pickup lock.
    if target in ("ACCEPTED", "READY"):
        if getattr(db, "postgres", False):
            db.execute("SELECT id FROM orders WHERE id=? FOR NO KEY UPDATE", (order_id,))
    else:
        dispatch.lock_order(db, order_id)
    row = authorized(db, user, order_id)
    current = row["status"]
    if target == "CANCELLED":
        if current not in ("PLACED","ACCEPTED","READY"):
            fail(409, "INVALID_TRANSITION", "Cannot cancel an order after pickup or closure.")
        if user["role"] not in ("restaurant","admin") and not (current == "PLACED" and user["role"] == "customer"):
            fail(403, "FORBIDDEN", "Only the restaurant or admin can cancel after acceptance.")
    elif NEXT.get(current) != target:
        fail(409, "INVALID_TRANSITION", f"Cannot change {current} to {target}.")
    elif target in ("ACCEPTED", "READY"):
        require(user, "restaurant", row["restaurant_id"])
        if not row["paid"]:
            fail(409, "PAYMENT_REQUIRED", "Verified payment is required.")
    else:
        require(user, "rider", row["rider_id"])
        if not row["rider_id"]:
            fail(409, "NO_RIDER", "Accept the offer before pickup.")
    if row["rider_id"]:
        dispatch.lock_rider(db, row["rider_id"])
    now = time.time()
    db.execute("UPDATE orders SET status=?,stage_since=? WHERE id=?", (target,now,order_id))
    if target == "READY":
        db.execute("INSERT INTO jobs(kind,order_id,due) VALUES('dispatch',?,?)", (order_id,now))
    if target in ("CANCELLED","DELIVERED"):
        dispatch.release(db, order_id)
    return emit(db, order_id, "status")


def evidence(db, row):
    result = db.execute("""SELECT count(*) FILTER (WHERE status='EXPIRED') AS expired,
                           count(*) FILTER (WHERE status='PENDING' AND expires>?) AS pending
                           FROM offers WHERE order_id=?""", (time.time(),row["id"])).fetchone()
    return dict(now=time.time(), promised_at=row["promised_at"], stage_since=row["stage_since"],
                pending_offer=bool(result["pending"]), expired_offers=result["expired"],
                no_rider=bool(row["no_rider"]))

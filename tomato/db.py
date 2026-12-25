"""Transaction boundaries, durable event stream and shared tracking projection."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from fastapi import HTTPException


def uid():
    return uuid4().hex


def fail(status, code, message):
    raise HTTPException(status, {"code": code, "message": message})


def distance(lat1, lng1, lat2, lng2):
    a, b = math.radians(lat1), math.radians(lat2)
    c = math.sin((a - b) / 2)**2 + math.cos(a)*math.cos(b)*math.sin(math.radians(lng1 - lng2) / 2)**2
    return 12_742_000 * math.asin(min(1, math.sqrt(c)))


def connect(*, pooled=False):
    path = Path(os.getenv("TOMATO_DB", "data/tomato.db"))
    conn = sqlite3.connect(path, timeout=8, isolation_level=None, check_same_thread=not pooled)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.create_function("distance", 4, distance, deterministic=True)
    return conn


def initialize():
    Path(os.getenv("TOMATO_DB", "data/tomato.db")).parent.mkdir(parents=True, exist_ok=True)
    db = connect()
    try:
        db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf8"))
    finally:
        db.close()


@contextmanager
def write(db):
    if getattr(db, "postgres", False):
        with db.raw.transaction():
            yield db
        return
    # Acquire the writer lock BEFORE reading state. A failed transaction leaves
    # both the job and the previous state intact, even after process death.
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise


def snapshot(db, order_id):
    order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not order:
        fail(404, "NOT_FOUND", "Order not found.")
    result = {k: order[k] for k in ("id", "status", "total", "restaurant_id", "rider_id",
                                    "route_id", "stop_no", "promised_at")}
    result.update(paid=bool(order["paid"]), surge=bool(order["surge"]), stale=False, rider=None,
                  eta_seconds=0 if order["status"] == "DELIVERED" else None)
    if not order["rider_id"] or order["status"] in ("CANCELLED", "DELIVERED"):
        return result
    position = db.execute("SELECT * FROM locations WHERE rider_id=?", (order["rider_id"],)).fetchone()
    if position:
        result["last_seen"] = position["seen"]
    if not position or time.time() - position["seen"] >= 60:
        result["stale"] = True
        return result
    result["rider"] = {"lat": position["lat"], "lng": position["lng"]}
    point = position
    meters = 0
    pickup = order["status"] == "READY"
    if pickup:
        point = db.execute("SELECT lat,lng FROM actors WHERE id=?", (order["restaurant_id"],)).fetchone()
        meters = distance(position["lat"], position["lng"], point["lat"], point["lng"])
    if order["route_id"]:
        for stop in db.execute("""SELECT lat,lng FROM orders WHERE route_id=? AND stop_no<?
                               AND status IN ('READY','PICKED_UP') ORDER BY stop_no""",
                               (order["route_id"], order["stop_no"])):
            meters += distance(point["lat"], point["lng"], stop["lat"], stop["lng"])
            point = stop
    meters += distance(point["lat"], point["lng"], order["lat"], order["lng"])
    result["eta_seconds"] = math.ceil(meters / 5) + (60 if pickup else 0)
    return result


def emit(db, order_id, kind):
    data = snapshot(db, order_id)
    db.execute("INSERT INTO events(order_id,kind,at,body) VALUES(?,?,?,?)",
               (order_id, kind, time.time(), json.dumps(data, separators=(",", ":"))))
    return data

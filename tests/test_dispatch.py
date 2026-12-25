"""Race the actual SQLite transactions and worker, including a hard process exit."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from tomato import db, dispatch, models, orders


class DispatchTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, TOMATO_DB=str(Path(root) / "test.db")))
        # Control only domain time. SQLite, barriers and process timeouts remain real.
        self.now = time.time()
        clock = SimpleNamespace(time=lambda: self.now)
        for module in (orders, dispatch, db):
            self.enterContext(patch.object(module, "time", clock))
        self.enterContext(patch.multiple(dispatch, RADIUS=5000, SURGE=True, BATCH=True))
        db.initialize()
        self.conn = self.enterContext(closing(db.connect()))
        self.conn.executemany("INSERT INTO actors VALUES(?,'demo',?,0,0,0)",
                              [("shop", "restaurant"), ("c", "customer")])
        self.shop = dict(role="restaurant", sub="shop", scope="demo")

    def rider(self, name="r", lat=0, lng=0, capacity=2, age=0, scope="demo"):
        with db.write(self.conn):
            self.conn.execute("INSERT INTO actors VALUES(?,?,'rider',?,?,?)",
                              (name, scope, capacity, lat, lng))
            self.conn.execute("INSERT INTO locations(rider_id,lat,lng,seen) VALUES(?,?,?,?)",
                              (name, lat, lng, self.now - age))
            self.conn.executemany("INSERT INTO slots(rider_id,slot_no) VALUES(?,?)",
                                  [(name, i + 1) for i in range(capacity)])

    def ready(self, lat=0, lng=0):
        create = models.Create(restaurant_id="shop", dropoff=models.Point(lat=lat, lng=lng))
        with db.write(self.conn):
            row = orders.create(self.conn, dict(role="customer", sub="c", scope="demo"),
                                create, db.uid())
            data = models.PaymentData(order_id=row["id"], amount=row["total"])
            orders.pay(self.conn, models.Payment(id=db.uid(), type="payment.succeeded", data=data))
            for step in ("ACCEPTED", "READY"):
                orders.transition(self.conn, self.shop, row["id"], step)
        return row["id"]

    def offer(self, oid):
        return self.conn.execute("SELECT * FROM offers WHERE order_id=? AND status='PENDING'",
                                 (oid,)).fetchone()

    def accept(self, oid):
        offer = self.offer(oid)
        with db.write(self.conn):
            self.assertEqual(dispatch.accept(self.conn, offer["rider_id"], offer["id"]), oid)
            return db.emit(self.conn, oid, "assignment")

    def drain(self):
        for _ in range(500):
            if not dispatch.process_one(self.conn):
                return
        self.fail("Queue failed to stop when no work was due")

    def race(self, *actions):
        """Each contender starts behind one barrier with its own connection."""
        barrier = threading.Barrier(len(actions), timeout=8)

        def invoke(action):
            with closing(db.connect()) as local:
                barrier.wait()
                try:
                    return action(local)
                except HTTPException as exc:
                    return exc.status_code

        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            return list(pool.map(invoke, actions))

    def test_two_workers_compete_for_slots_then_serve_backlog(self):
        for i in range(100):
            self.rider(f"r{i}", lat=i / 10000)
        for _ in range(300):
            self.ready()

        def consume(conn):
            count = 0
            while dispatch.process_one(conn):
                count += 1
            return count

        self.assertEqual(sum(self.race(consume, consume)), 300)
        reservations = self.conn.execute("SELECT * FROM slots WHERE state='RESERVED'").fetchall()
        self.assertEqual(len(reservations), 200)
        self.assertEqual(len({r["order_id"] for r in reservations}), 200)
        self.assertEqual(self.conn.execute("SELECT sum(no_rider) FROM orders").fetchone()[0], 100)
        for slot in reservations:
            oid = slot["order_id"]
            self.accept(oid)
            rider = dict(role="rider", sub=slot["rider_id"], scope="demo")
            with db.write(self.conn):
                for step in ("PICKED_UP", "DELIVERED"):
                    orders.transition(self.conn, rider, oid, step)
        self.now += 4
        self.drain()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM offers").fetchone()[0], 300)
        self.assertEqual(self.conn.execute("SELECT sum(no_rider) FROM orders").fetchone()[0], 0)
        # Check transient occupancy, including reservations, even after release.
        held = {}
        for rider, oid, state in self.conn.execute(
                "SELECT rider_id,order_id,state FROM occupancy ORDER BY id"):
            active = held.setdefault(rider, set())
            if state == "RESERVED":
                self.assertNotIn(oid, active)
                active.add(oid)
            elif state == "OCCUPIED":
                self.assertIn(oid, active)
            else:
                active.remove(oid)
            self.assertLessEqual(len(active), 2)
        self.assertEqual(sum(map(len, held.values())), 100)

    def test_same_offer_eight_accepts_only_one_winner(self):
        self.rider(capacity=1)
        oid = self.ready()
        self.drain()
        offer = self.offer(oid)

        def attempt(conn):
            with db.write(conn):
                return dispatch.accept(conn, "r", offer["id"])

        results = self.race(*([attempt] * 8))
        self.assertCountEqual(results, [oid] + [409] * 7)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM assignments").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)

    def test_cancel_racing_accept_always_releases_reservation(self):
        self.rider(capacity=1)
        oid = self.ready()
        self.drain()
        offer_id = self.offer(oid)["id"]

        def accept(conn):
            with db.write(conn):
                return dispatch.accept(conn, "r", offer_id)

        def cancel(conn):
            with db.write(conn):
                return orders.transition(conn, self.shop, oid, "CANCELLED")["status"]

        win, final = self.race(accept, cancel)
        self.assertIn(win, [oid, 409])
        self.assertEqual(final, "CANCELLED")
        self.assertIsNone(self.offer(oid))
        self.assertEqual(self.conn.execute("SELECT state FROM slots").fetchone()[0], "FREE")
        self.assertFalse(self.conn.execute("SELECT * FROM assignments WHERE completed IS NULL").fetchall())

    def test_waiting_for_writer_crosses_deadline_then_next_rider_wins(self):
        self.rider("near")
        self.rider("next", lat=.01)
        oid = self.ready()
        self.drain()
        initial = self.offer(oid)
        self.assertEqual(initial["expires"] - initial["issued"], 30)
        self.now = initial["expires"] - .001
        started = threading.Event()

        def attempt():
            with closing(db.connect()) as local:
                local.set_trace_callback(lambda sql: started.set() if sql == "BEGIN IMMEDIATE" else None)
                with db.write(local):
                    dispatch.accept(local, "near", initial["id"])

        with ThreadPoolExecutor(max_workers=1) as pool:
            with db.write(self.conn):
                future = pool.submit(attempt)
                self.assertTrue(started.wait(4))
                self.assertFalse(future.done())
                self.now = initial["expires"]
            with self.assertRaises(HTTPException) as err:
                future.result(timeout=5)
            self.assertEqual(err.exception.detail["code"], "OFFER_EXPIRED")
        self.drain()
        new = self.offer(oid)
        self.assertNotEqual(new["id"], initial["id"])
        self.assertEqual(new["rider_id"], "next")
        self.accept(oid)
        # Re-delivery of the old timeout job cannot clear the winning slot.
        self.conn.execute("INSERT INTO jobs(kind,order_id,offer_id,due) VALUES('expire',?,?,?)",
                          (oid, initial["id"], self.now))
        self.drain()
        slot = self.conn.execute("SELECT * FROM slots WHERE order_id=?", (oid,)).fetchone()
        self.assertEqual((slot["state"], slot["offer_id"]), ("OCCUPIED", new["id"]))

    def test_accept_just_before_expiry(self):
        self.rider()
        oid = self.ready()
        self.drain()
        self.now = self.offer(oid)["expires"] - .001
        self.assertEqual(self.accept(oid)["rider_id"], "r")
        self.now += .002
        self.drain()
        self.assertEqual(self.conn.execute("SELECT state FROM slots WHERE order_id=?", (oid,)).fetchone()[0],
                         "OCCUPIED")

    def test_expiry_and_accept_race_at_exact_deadline(self):
        self.rider("first")
        self.rider("second", lat=.002)
        oid = self.ready()
        self.drain()
        offer = self.offer(oid)
        self.now = offer["expires"]

        def accept(conn):
            with db.write(conn):
                return dispatch.accept(conn, "first", offer["id"])

        status, processed = self.race(accept, dispatch.process_one)
        self.assertEqual(status, 409)
        self.assertIs(processed, True)
        self.drain()
        self.assertEqual(self.offer(oid)["rider_id"], "second")
        self.assertFalse(self.conn.execute("SELECT * FROM assignments").fetchall())
        self.assertFalse(self.conn.execute(
            "SELECT * FROM slots WHERE rider_id='first' AND state<>'FREE'").fetchall())

    def test_freshness_scope_distance_ties_and_recovery(self):
        self.rider("silent", age=60)
        self.rider("other", scope="other")
        self.rider("outside", lat=.05)
        self.rider("b", lat=.01, age=59.999)
        self.rider("a", lat=-.01, age=59.999)
        oid = self.ready()
        self.drain()
        self.assertEqual(self.offer(oid)["rider_id"], "a")
        self.now += .001
        with self.assertRaises(HTTPException) as err:
            self.accept(oid)
        self.assertEqual(err.exception.detail["code"], "RIDER_OFFLINE")
        self.now += 30
        self.drain()
        self.assertIsNone(self.offer(oid))
        self.conn.execute("UPDATE locations SET seen=? WHERE rider_id='silent'", (self.now,))
        self.now += 4
        self.drain()
        self.assertEqual(self.offer(oid)["rider_id"], "silent")

    def test_date_line_and_exact_distance_exclude_bounding_box_corner(self):
        self.conn.execute("UPDATE actors SET lng=179.999 WHERE id='shop'")
        self.rider("corner", lat=.04, lng=179.959)
        oid = self.ready()
        self.drain()
        self.assertIsNone(self.offer(oid))
        self.rider("across", lng=-179.999)
        self.now += 4
        self.drain()
        self.assertEqual(self.offer(oid)["rider_id"], "across")

    def test_batch_reorders_shared_route_promotes_survivor_and_releases_one_slot(self):
        self.rider()
        far, near = self.ready(.005), self.ready(.004)
        self.drain()
        self.accept(far)
        self.accept(near)
        first, last = db.snapshot(self.conn, near), db.snapshot(self.conn, far)
        self.assertEqual(first["route_id"], last["route_id"])
        self.assertEqual((first["stop_no"], last["stop_no"]), (1, 2))
        self.assertGreater(last["eta_seconds"], first["eta_seconds"])
        third = self.ready(.003)
        self.drain()
        self.assertIsNone(self.offer(third))
        with db.write(self.conn):
            orders.transition(self.conn, self.shop, near, "CANCELLED")
        self.assertEqual(db.snapshot(self.conn, far)["stop_no"], 1)
        self.now += 4
        self.drain()
        self.assertEqual(self.offer(third)["rider_id"], "r")
        self.assertEqual(self.conn.execute("SELECT state FROM slots WHERE order_id=?", (far,)).fetchone()[0],
                         "OCCUPIED")

    def test_batch_rejects_detour_and_missed_promise(self):
        self.rider(capacity=3)
        a, b, c = self.ready(-.004), self.ready(.004), self.ready(.0041)
        self.conn.execute("UPDATE orders SET promised_at=? WHERE id=?", (self.now + 10, c))
        self.drain()
        # The first pair is under 1 km apart but would add over 750 m to one trip.
        routes = [self.accept(x)["route_id"] for x in (a, b, c)]
        self.assertEqual(len(set(routes)), 3)

    def test_surge_expands_only_for_backlog_and_stays_bounded(self):
        self.rider("outer", lat=.06)
        self.rider("beyond", lat=.1)
        first = self.ready()
        self.drain()
        self.assertIsNone(self.offer(first))
        second, third = self.ready(), self.ready()
        with patch.object(dispatch, "SURGE", False):
            self.now += 4
            self.drain()
            self.assertTrue(all(self.offer(x) is None for x in (first, second, third)))
        self.now += 4
        self.drain()
        offered = self.conn.execute("SELECT rider_id,surge FROM offers").fetchall()
        self.assertEqual([tuple(o) for o in offered], [("outer", 1), ("outer", 1)])
        self.now += 4
        self.drain()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM offers").fetchone()[0], 2)

    def test_process_dies_between_reservation_and_commit_then_worker_resumes(self):
        self.rider()
        oid = self.ready()
        child = """
import os
from tomato import db, dispatch
def crash(conn, oid, kind):
    assert not conn.execute("SELECT * FROM jobs WHERE kind='dispatch'").fetchall()
    assert conn.execute("SELECT * FROM slots WHERE state='RESERVED'").fetchone()
    assert conn.execute("SELECT * FROM jobs WHERE kind='expire'").fetchone()
    os._exit(42)
dispatch.emit = crash
dispatch.process_one(db.connect())
"""
        result = subprocess.run([sys.executable, "-c", child], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIsNone(self.offer(oid))
        self.assertEqual(self.conn.execute("SELECT kind FROM jobs").fetchone()[0], "dispatch")
        self.assertFalse(self.conn.execute("SELECT * FROM occupancy").fetchall())
        stop = threading.Event()
        worker = threading.Thread(target=dispatch.run, args=(stop,), daemon=True)
        worker.start()
        try:
            until = time.monotonic() + 5
            while not self.offer(oid) and time.monotonic() < until:
                time.sleep(.01)
            self.assertEqual(self.offer(oid)["rider_id"], "r")
        finally:
            stop.set()
            worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.conn.execute("SELECT count(*) FROM offers").fetchone()[0], 1)

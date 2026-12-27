"""Exercise delayed delivery, redelivery and scoped job claims without cloud credentials."""
import asyncio
from contextlib import contextmanager, closing
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from tomato import cloud, db, models, orders


class QueueTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, TOMATO_DB=str(Path(root) / "queue.db")))
        db.initialize()
        self.conn = self.enterContext(closing(db.connect()))
        self.conn.executemany("INSERT INTO actors VALUES(?,'s',?,?,0,0)",
                              [("restaurant","restaurant",0), ("r","rider",2), ("c","customer",0)])
        self.conn.executemany("INSERT INTO slots(rider_id,slot_no) VALUES('r',?)", [(1,),(2,)])
        self.conn.execute("INSERT INTO locations(rider_id,lat,lng,seen) VALUES('r',0,0,?)", (db.time.time(),))
        self.shop = dict(role="restaurant", sub="restaurant", scope="s")
        self.send = self.enterContext(patch.object(cloud,"send",new_callable=AsyncMock))

        @contextmanager
        def worker_connection():
            with closing(db.connect()) as conn:
                yield conn

        self.enterContext(patch.object(cloud.neon, "connection", worker_connection))

    def ready(self):
        with db.write(self.conn):
            row = orders.create(self.conn,dict(role="customer", sub="c", scope="s"),
                                models.Create(restaurant_id="restaurant"),db.uid())
            payment = models.Payment(id=db.uid(),type="payment.succeeded",
                                     data=models.PaymentData(order_id=row["id"],amount=row["total"]))
            orders.pay(self.conn,payment)
            orders.transition(self.conn,self.shop,row["id"],"ACCEPTED")
            orders.transition(self.conn,self.shop,row["id"],"READY")
        return row["id"]

    def test_scoped_wakeup_duplicate_and_closed_order(self):
        older = self.ready()
        target = self.ready()
        asyncio.run(cloud.consume(target))
        asyncio.run(cloud.consume(target))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM offers").fetchone()[0],1)
        self.assertEqual(self.conn.execute("SELECT order_id FROM offers").fetchone()[0],target)
        self.assertEqual(self.conn.execute("SELECT kind FROM jobs WHERE order_id=?", (older,)).fetchone()[0],"dispatch")
        self.assertEqual(self.send.await_args.args, ("tomato-dispatch", {"order_id":target}))
        self.assertIn(self.send.await_args.kwargs["delay"], (29,30))
        with db.write(self.conn):
            orders.transition(self.conn,self.shop,target,"CANCELLED")
        self.send.reset_mock()
        asyncio.run(cloud.consume(target))
        self.send.assert_not_awaited()

    def test_failed_followup_publication_is_recoverable(self):
        target = self.ready()
        self.send.side_effect = RuntimeError("simulated broker outage")
        with self.assertRaises(RuntimeError):
            asyncio.run(cloud.consume(target))
        self.assertEqual(self.conn.execute("SELECT kind FROM jobs").fetchone()[0],"expire")
        self.send.side_effect = None
        asyncio.run(cloud.consume(target))
        self.assertEqual(self.send.await_count, 2)  # one failed attempt, one retry
        self.assertEqual(self.conn.execute("SELECT count(*) FROM slots WHERE state='RESERVED'").fetchone()[0],1)

    def test_inbox_repairs_only_overdue_work_in_the_same_fleet(self):
        target = self.ready()
        self.conn.execute("UPDATE jobs SET due=due-10")
        self.assertFalse(cloud.delayed_jobs(self.conn,"other"))
        rows = cloud.delayed_jobs(self.conn,"s")
        asyncio.run(cloud.recover(rows))
        self.send.assert_awaited_once()
        self.assertEqual(self.send.await_args.args[1],{"order_id":target})
        self.assertEqual(self.conn.execute("SELECT count(*) FROM offers").fetchone()[0],0)

    def test_idle_dispatch_is_visible_and_becomes_active_when_rider_returns(self):
        target = self.ready()
        now = db.time.time() + cloud.DISPATCH_WINDOW + 10
        with patch.object(cloud.time, "time", return_value=now):
            asyncio.run(cloud.consume(target))
        self.send.assert_not_awaited()
        due = self.conn.execute("SELECT due FROM jobs").fetchone()[0]
        self.assertEqual(cloud.queue_health(self.conn, due - 1)["dormant_dispatch_jobs"], 0)
        self.conn.execute("INSERT INTO actors VALUES('r2','other','rider',1,0,0)")
        self.conn.execute("INSERT INTO locations(rider_id,lat,lng,seen) VALUES('r2',0,0,?)", (due,))
        self.assertEqual(cloud.queue_health(self.conn, due + 5), {
            "oldest_due_seconds": 5, "active_oldest_due_seconds": 0, "dormant_dispatch_jobs": 1,
        })
        self.conn.execute("UPDATE locations SET seen=? WHERE rider_id='r'", (due + 6,))
        self.assertEqual(cloud.queue_health(self.conn, due + 7), {
            "oldest_due_seconds": 7, "active_oldest_due_seconds": 7, "dormant_dispatch_jobs": 0,
        })

    def test_overdue_expiry_and_stalled_early_retry_are_active(self):
        expires = self.ready()
        asyncio.run(cloud.consume(expires))
        stalled = self.ready()
        now = db.time.time() + cloud.DISPATCH_WINDOW + 200
        self.conn.execute("UPDATE jobs SET due=? WHERE order_id=?", (now - 7, expires))
        self.conn.execute("UPDATE orders SET no_rider=1 WHERE id=?", (stalled,))
        self.conn.execute("UPDATE jobs SET due=? WHERE order_id=?", (now - 205, stalled))
        expected = {"oldest_due_seconds": 205, "active_oldest_due_seconds": 205,
                    "dormant_dispatch_jobs": 0}
        self.assertEqual(cloud.queue_health(self.conn, now), expected)
        self.conn.execute("UPDATE jobs SET due=? WHERE order_id=?", (now - 10, stalled))
        metrics = cloud.queue_health(self.conn, now)
        self.assertEqual(metrics["dormant_dispatch_jobs"], 1)
        self.assertEqual(metrics["active_oldest_due_seconds"], 7)
        self.assertEqual(metrics["oldest_due_seconds"], 10)

"""Black-box integration tests with real HTTP, workers, SQLite WAL and SSE."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import httpx
import uvicorn

from tomato import auth
from tomato.api import app
from tomato.db import connect, write


def headers(actor):
    return {"Authorization": "Bearer " + actor["token"]}


def read_event(lines):
    for line in lines:
        if line.startswith("id: "):
            seq = int(line[4:])
        if line.startswith("data: "):
            return seq, json.loads(line[6:])
    raise AssertionError("Stream ended early")


def sign(raw, delta=0):
    stamp = str(int(time.time()) + delta)
    secret = os.environ["PAYMENT_WEBHOOK_SECRET"].encode()
    signature = hmac.digest(secret, stamp.encode() + b"." + raw, "sha256").hex()
    return {"Content-Type": "application/json", "X-Signature": f"t={stamp},v1={signature}"}


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        # An evaluator may have the production CLI environment loaded. The API
        # resolves CLOUD at import, so override the module flag as well.
        cls.enterClassContext(patch("tomato.api.CLOUD", False))
        settings = patch.dict(os.environ, TOMATO_DB=str(Path(tmp.name)/"http.db"),
                              TOMATO_CLOUD="false", VERCEL_ENV="test", DATABASE_URL="",
                              JWT_SECRET=secrets.token_hex(32), PAYMENT_WEBHOOK_SECRET=secrets.token_hex(16),
                              WORKERS="2", ENABLE_EVAL_ACTORS="true")
        settings.start()
        cls.addClassCleanup(settings.stop)
        cls.start_service()
        cls.addClassCleanup(cls.stop_service)

    @classmethod
    def start_service(cls):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        cls.server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="none"))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={"sockets": [sock]}, daemon=True)
        cls.thread.start()
        for _ in range(300):
            if cls.server.started:
                break
            time.sleep(.02)
        if not cls.server.started:
            raise RuntimeError("Uvicorn did not start")
        cls.client = httpx.Client(base_url=f"http://127.0.0.1:{sock.getsockname()[1]}", timeout=10, trust_env=False)

    @classmethod
    def stop_service(cls):
        cls.client.close()
        cls.server.should_exit = True
        cls.thread.join(12)
        if cls.thread.is_alive():
            raise RuntimeError("Server did not stop")

    def setUp(self):
        self.seed = dict(riders=2, customers=2, restaurants=1, rider_capacity=2, near=dict(lat=0,lng=0))
        data = self.client.post("/api/eval/actors", json=self.seed).raise_for_status().json()
        self.r, self.far = data["riders"]
        self.c, self.other = data["customers"]
        self.shop = data["restaurants"][0]
        self.admin = {"token": auth.issue("operator","admin","ops")}
        self.body = dict(restaurant_id=self.shop["id"], dropoff=dict(lat=0,lng=.01))

    def create(self, key="abc", owner=None, body=None):
        return self.client.post("/api/orders", headers={**headers(owner or self.c),"Idempotency-Key":key},
                                json=body or self.body)

    def status(self, order, state, actor=None):
        return self.client.post(f"/api/orders/{order['id']}/status",
                                headers=headers(actor or self.shop), json=dict(status=state))

    def pay(self, order, event_id="evt", delta=0, tamper=False, amount=None, kind="payment.succeeded"):
        raw = json.dumps({"type":kind, "id": event_id + order["id"],
                          "data":{"amount":amount or order["total"], "order_id":order["id"]}}, indent=1).encode()
        return self.client.post("/api/payments/webhook", content=raw + (b" " if tamper else b""),
                                headers=sign(raw, delta))

    def ping(self, rider, lng=0):
        return self.client.post(f"/api/riders/{rider['id']}/location", headers=headers(rider),
                                json=dict(lat=0,lng=lng)).raise_for_status()

    def ready(self, key="abc"):
        order = self.create(key).raise_for_status().json()
        self.pay(order).raise_for_status()
        self.status(order,"ACCEPTED").raise_for_status()
        return self.status(order,"READY").raise_for_status().json()

    def offer(self, rider, order, timeout=6):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            reply = self.client.get(f"/api/riders/{rider['id']}/offers", headers=headers(rider))
            for item in reply.raise_for_status().json()["offers"]:
                if item["order_id"] == order["id"]:
                    return f"/api/riders/{rider['id']}/offers/{item['offer_id']}/accept"
            time.sleep(.05)
        self.fail("No matching offer")

    def ask(self, order, actor=None, question="why is it late?"):
        return self.client.post("/api/support/ask", headers=headers(actor or self.c),
                                json={"order_id":order["id"], "question":question})

    def test_public_contract(self):
        health = self.client.get("/health").raise_for_status().json()
        self.assertTrue(health["ok"] and health["evaluation"])
        self.assertEqual(health["storage"], "sqlite")
        self.assertIn("SwaggerUI", self.client.get("/docs").text)
        paths = self.client.get("/openapi.json").json()["paths"]
        for method, routes in {
            "get": ("orders/{id}", "orders/{id}/track", "riders/{id}/offers"),
            "post": ("orders", "eval/actors", "support/ask", "payments/webhook",
                     "orders/{id}/status", "riders/{id}/location", "riders/{id}/offers/{offerId}/accept"),
        }.items():
            for route in routes:
                self.assertIn(method, paths["/api/" + route], route)
        for route, header in (("orders", "Idempotency-Key"), ("payments/webhook", "X-Signature")):
            params = paths["/api/" + route]["post"]["parameters"]
            self.assertIn(header, [p["name"] for p in params if p["in"] == "header" and p["required"]])
        self.assertEqual(set(self.r), {"id", "token", "capacity"})
        self.assertEqual(self.r["capacity"], self.seed["rider_capacity"])
        for actor in (self.shop, self.c):
            self.assertEqual(set(actor), {"id", "token"})
        self.ping(self.r)
        order = self.ready()
        self.assertTrue({"id", "status", "total"} <= order.keys())
        self.offer(self.r, order)
        inbox = self.client.get(f"/api/riders/{self.r['id']}/offers", headers=headers(self.r)).json()
        self.assertEqual(set(inbox), {"offers"})
        self.assertEqual(set(inbox["offers"][0]), {"offer_id", "order_id"})
        self.status(order, "CANCELLED").raise_for_status()

    def test_authentication_ownership_and_validation(self):
        order = self.create().json()
        url = "/api/orders/"+order["id"]
        errors = [
            (self.client.get(url),401),
            (self.client.get(url,headers={"Authorization":"Bearer bad"}),401),
            (self.client.get(url,headers=headers(self.other)),404),
            (self.client.get(url+"/track",headers=headers(self.other)),404),
            (self.ask(order,self.other),404),
            (self.client.get("/api/admin/delays",headers=headers(self.c)),403),
            (self.create(owner=self.r),403),
            (self.create(body={**self.body,"total":1}),422),
            (self.client.post("/api/orders",headers=headers(self.c),json=self.body),422),
            (self.client.post("/api/riders/"+self.r["id"]+"/location",headers=headers(self.far),
                              json=dict(lat=1,lng=2)),403),
            (self.client.post("/api/riders/"+self.r["id"]+"/location",headers=headers(self.r),
                              json=dict(lat=100,lng=2)),422),
        ]
        for response, expected in errors:
            self.assertEqual(response.status_code, expected, response.text)
            self.assertEqual(set(response.json()["error"]), {"code","message","request_id"})
        with patch.dict(os.environ, ENABLE_EVAL_ACTORS="false"):
            self.assertEqual(self.client.post("/api/eval/actors",json=self.seed).status_code,404)

    def test_idempotency_webhook_races_and_order_guards(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            created = list(pool.map(lambda _: self.create().raise_for_status().json(), range(12)))
            order = created[0]
            self.assertTrue(all(o==order for o in created))
            self.assertEqual(order["total"],12900)
            self.assertEqual(self.create(body={"restaurant_id":self.shop["id"]}).status_code,409)
            self.assertNotEqual(self.create(owner=self.other).json()["id"],order["id"])
            for bad in [self.status(order,"ACCEPTED"), self.status(order,"DELIVERED"),
                        self.pay(order,amount=1), self.pay(order,tamper=True), self.pay(order,delta=-360),
                        self.pay(order,delta=360), self.pay(order,kind="payment.failed")]:
                self.assertIn(bad.status_code,(401,409,422))
            self.assertFalse(self.client.get("/api/orders/"+order["id"],headers=headers(self.c)).json()["paid"])
            statuses = list(pool.map(lambda _: self.pay(order).status_code, range(8)))
            self.assertEqual(sorted(statuses),[200]+[409]*7)
            self.assertEqual(self.pay(order,"fresh").status_code,409)
            self.assertEqual(self.status(order,"ACCEPTED",self.c).status_code,403)
            self.status(order,"ACCEPTED").raise_for_status()
            self.ping(self.r)
            statuses = list(pool.map(lambda _: self.status(order,"READY").status_code, range(6)))
            self.assertEqual(sorted(statuses),[200]+[409]*5)
            self.assertEqual(self.create().json(),order)
            path = self.offer(self.r,order)
            self.assertEqual(self.client.post(path,headers=headers(self.far)).status_code,403)
            replies = list(pool.map(lambda _: self.client.post(path,headers=headers(self.r)).status_code, range(8)))
            self.assertEqual(sorted(replies),[200]+[409]*7)
        self.status(order,"CANCELLED").raise_for_status()
        self.assertEqual(self.status(order,"PICKED_UP",self.r).status_code,409)
        with closing(connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM slots WHERE order_id=?", (order["id"],)).fetchone()[0],0)

    def test_stream_eta_support_and_resume(self):
        self.ping(self.far,.02)
        self.ping(self.r,.002)
        order = self.ready()
        url = "/api/orders/" + order["id"] + "/track"
        with self.client.stream("GET", url, headers=headers(self.c)) as response:
            self.assertIn("text/event-stream", response.headers["content-type"])
            lines = response.iter_lines()
            self.assertEqual(read_event(lines)[1]["status"],"READY")
            path = self.offer(self.r,order)
            self.client.post(path,headers=headers(self.r)).raise_for_status()
            seq, first = read_event(lines)
            while first["rider_id"] is None:
                seq, first = read_event(lines)
            self.assertEqual(first["rider_id"],self.r["id"])
        self.status(order,"PICKED_UP",self.r).raise_for_status()
        self.assertEqual(self.status(order,"CANCELLED").status_code,409)
        self.ping(self.r,.008)
        answer = self.ask(order,question="Where is my order?").raise_for_status().json()
        self.assertEqual(answer["status"],"PICKED_UP")
        self.assertEqual(answer["tool_calls"],["get_order_snapshot"])
        delay = self.ask(order).raise_for_status().json()
        self.assertIn("get_delay_evidence", delay["tool_calls"])
        self.assertEqual(delay["reason"],"NOT_LATE")
        self.status(order,"DELIVERED",self.r).raise_for_status()
        self.ping(self.r,.009)
        with self.client.stream("GET",url,headers={**headers(self.c),"Last-Event-ID":str(seq)}) as resumed:
            snapshots = [json.loads(s[6:]) for s in resumed.iter_lines() if s.startswith("data: ")]
        self.assertEqual([e["status"] for e in snapshots],["PICKED_UP","PICKED_UP","DELIVERED"])
        self.assertLess(snapshots[1]["eta_seconds"],first["eta_seconds"])
        self.assertEqual(snapshots[1]["eta_seconds"],answer["eta_seconds"])
        self.assertEqual(snapshots[-1]["eta_seconds"],0)
        self.assertIsNone(snapshots[-1]["rider"])

    def test_stale_and_ops(self):
        order = self.ready()
        with closing(connect()) as db, write(db):
            db.execute("UPDATE orders SET promised_at=?,no_rider=1 WHERE id=?", (time.time()-1,order["id"]))
        result = self.ask(order).json()
        self.assertEqual(result["reason"],"NO_ELIGIBLE_RIDER")
        ops = self.client.get("/api/admin/delays",headers=headers(self.admin)).raise_for_status().json()
        self.assertIn((order["id"], result["reason"]),[(o["order_id"],o["reason"]) for o in ops["orders"]])
        self.ping(self.r)
        self.client.post(self.offer(self.r, order),headers=headers(self.r)).raise_for_status()
        with closing(connect()) as db, write(db):
            db.execute("UPDATE locations SET seen=seen-61 WHERE rider_id=?", (self.r["id"],))
        stale = self.ask(order).json()
        self.assertEqual(stale["reason"],"LOCATION_STALE")
        self.assertIsNone(stale["eta_seconds"])
        self.ping(self.r)
        self.assertIsNotNone(self.ask(order).json()["eta_seconds"])

    def test_rate_limit_and_isolation(self):
        order = self.create().json()
        second = self.create(owner=self.other).json()
        for _ in range(30):
            self.ask(order).raise_for_status()
        denied = self.ask(order)
        self.assertEqual(denied.status_code,429)
        self.assertGreater(int(denied.headers["retry-after"]),0)
        self.ask(second,self.other).raise_for_status()
        self.client.get("/api/orders/"+order["id"],headers=headers(self.c)).raise_for_status()

    def test_restart_with_pending_work(self):
        order = self.ready()
        self.stop_service()
        self.start_service()
        self.ping(self.r)
        self.client.post(self.offer(self.r,order),headers=headers(self.r)).raise_for_status()

    @unittest.skipUnless(os.getenv("TOMATO_LONG_TESTS") == "1","set TOMATO_LONG_TESTS=1 for wall time")
    def test_real_deadlines_and_limit_reset(self):
        self.ping(self.r,.001)
        self.ping(self.far,.005)
        order = self.ready()
        first = self.offer(self.r, order)
        for _ in range(30):
            self.ask(order).raise_for_status()
        self.assertEqual(self.ask(order).status_code,429)
        time.sleep(30.2)
        self.assertEqual(self.client.post(first,headers=headers(self.r)).status_code,409)
        self.client.post(self.offer(self.far,order),headers=headers(self.far)).raise_for_status()
        time.sleep(30.2)
        self.assertEqual(self.ask(order).raise_for_status().json()["reason"],"LOCATION_STALE")
        self.ping(self.far)
        self.assertIsNotNone(self.ask(order).json()["eta_seconds"])

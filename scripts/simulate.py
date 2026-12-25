"""Drive a real Tomato Live API. Use only on a deployment you control.

Set PAYMENT_WEBHOOK_SECRET to the deployment's mock secret. Run from repo root:
    python scripts/simulate.py --profile eval --db data/tomato.db
    python scripts/simulate.py --profile g2 --orders 10 --riders 5 --duration 5

All domain mutations go through HTTP. --db is optional read-only verification.
"""

import argparse
import asyncio
import collections
import datetime
import hmac
import json
import math
import os
import random
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv


PROFILES = {"g2": (200, 40), "eval": (300, 120), "saturation": (300, 20)}
NEAR = {"lat": 12.9716, "lng": 77.5946}
STAGES = ("created", "paid", "ready", "offered", "assigned", "picked_up", "delivered")


def quantiles(values):
    """All intervals in seconds, reported as milliseconds."""
    values = sorted(values)
    if not values:
        return {"n": 0}
    return {"n": len(values), **{
        key: round(1000 * values[math.ceil(q * len(values)) - 1], 2)
        for key, q in (("p50", .5), ("p95", .95), ("max", 1))
    }}


def signed_payment(order, secret):
    """Sign exactly the saved bytes supplied to httpx."""
    event = {"id": uuid.uuid4().hex, "type": "payment.succeeded",
             "data": {"order_id": order["id"], "amount": order["total"]}}
    raw = json.dumps(event, separators=(",", ":")).encode()
    t = str(int(time.time()))
    mac = hmac.digest(secret, t.encode() + b"." + raw, "sha256").hex()
    return {"content": raw, "headers": {
        "Content-Type": "application/json", "X-Signature": f"t={t},v1={mac}"}}


class Simulation:
    def __init__(self, args, client):
        self.a, self.client = args, client
        self.secret = os.environ["PAYMENT_WEBHOOK_SECRET"].encode()
        self.run_id = uuid.uuid4().hex
        self.random = random.Random(args.seed)
        self.http = collections.Counter()
        self.timing = collections.defaultdict(list)
        self.stages = {stage: {} for stage in STAGES}
        self.owners = {}
        self.winners = {}
        self.offers_seen = set()
        self.active = collections.Counter()
        self.peak = 0
        self.errors = collections.Counter()
        self.streams_closed = 0
        self.verified = 0
        self.duplicate_probes = 0
        self.tasks = set()
        self.release = asyncio.Event()
        self.held = None
        self.stop = False
        self.start = time.monotonic()
        self.generated = False
        if args.profile != "saturation":
            self.release.set()

    def spawn(self, coroutine, name):
        async def guarded():
            try:
                await coroutine
            except Exception as exc:
                # Do not include request bodies, headers, tokens or database paths.
                self.errors[f"{name}: {type(exc).__name__}"] += 1
        task = asyncio.create_task(guarded())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def elapsed(self):
        return time.monotonic() - self.start

    def mark(self, stage, oid):
        self.stages[stage].setdefault(oid, self.elapsed())

    async def request(self, operation, path, actor=None, *, method="POST", **kwargs):
        headers = kwargs.pop("headers", {})
        if actor:
            headers["Authorization"] = f"Bearer {actor['token']}"
        began = time.monotonic()
        response = await self.client.request(method, "/api/" + path, headers=headers, **kwargs)
        self.timing[operation].append(time.monotonic() - began)
        self.http[str(response.status_code)] += 1
        if response.is_error:
            if operation == "accept" and response.status_code == 409:
                return None
            self.errors[f"{operation}: HTTP {response.status_code}"] += 1
            response.raise_for_status()
        return response.json() if response.content else {}

    async def status(self, oid, actor, status):
        response = await self.request(status, f"orders/{oid}/status", actor, json={"status": status})
        if response.get("status", status) != status:
            raise ValueError("Unexpected order state")
        if status != "ACCEPTED":
            self.mark(status.lower(), oid)

    async def track(self, oid, owner):
        auth = {"Authorization": "Bearer " + owner["token"]}
        async with self.client.stream("GET", f"/api/orders/{oid}/track", headers=auth,
                                      timeout=httpx.Timeout(20, read=None)) as response:
            response.raise_for_status()
            if "text/event-stream" not in response.headers.get("content-type", ""):
                raise ValueError("Not an event stream")
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                if event.get("order_id", event.get("id")) != oid:
                    raise ValueError("Cross-order event")
                if event.get("event_at") is not None:
                    self.timing["sse_wall_clock_lag"].append(time.time() - event["event_at"])
                if event.get("status") == "DELIVERED":
                    self.streams_closed += 1
                    return
        raise EOFError("Stream ended before delivery")

    async def place(self, i):
        owner = self.customers[i % len(self.customers)]
        body = {"restaurant_id": self.shop["id"], "items": [{"sku": "meal", "quantity": 1}],
                "dropoff": {"lat": NEAR["lat"] + .005 + self.random.random() * .001,
                            "lng": NEAR["lng"] + .004 + self.random.random() * .001}}
        headers = {"Idempotency-Key": f"{self.run_id}-{i}"}
        order = await self.request("create", "orders", owner, json=body, headers=headers)
        oid = order["id"]
        if oid in self.owners:
            raise ValueError("Duplicate ID on distinct keys")
        self.owners[oid] = owner
        self.mark("created", oid)
        if i < self.a.streams:
            self.spawn(self.track(oid, owner), "SSE")
        await self.request("payment", "payments/webhook", **signed_payment(order, self.secret))
        self.mark("paid", oid)
        await self.status(oid, self.shop, "ACCEPTED")
        await self.status(oid, self.shop, "READY")

    async def generate(self):
        # Reserve a small margin for the final payment and READY response.
        period = (self.a.arrival_window or self.a.duration * .98) / self.a.orders
        for i in range(self.a.orders):
            await asyncio.sleep(max(0, period * i - self.elapsed()))
            self.spawn(self.place(i), "order")
        self.generated = True

    async def handle_offer(self, rider, offer, probe):
        rid, oid = rider["id"], offer["order_id"]
        path = f"riders/{rid}/offers/{offer['offer_id']}/accept"
        if self.a.accept_delay:
            await asyncio.sleep(self.a.accept_delay)
        responses = await asyncio.gather(*(
            self.request("accept", path, rider) for _ in range(2 if probe else 1)))
        accepted = sum(response is not None for response in responses)
        if probe:
            self.duplicate_probes += 1
        if not accepted:
            self.errors["no accept succeeded"] += 1
            return
        if accepted > 1:
            self.errors["multiple accepted responses"] += 1
        if oid in self.winners:
            self.errors["duplicate assignment"] += 1
            return
        self.winners[oid] = rid
        self.mark("assigned", oid)
        self.active[rid] += 1
        self.peak = max(self.peak, self.active[rid])
        if self.active[rid] > rider["capacity"]:
            self.errors["capacity exceeded"] += 1
        await self.release.wait()
        await self.status(oid, rider, "PICKED_UP")
        await asyncio.sleep(self.a.trip)
        await self.status(oid, rider, "DELIVERED")
        self.active[rid] -= 1
        final = await self.request("verify", f"orders/{oid}", self.owners[oid], method="GET")
        if final["status"] != "DELIVERED" or final["rider_id"] != rid or not final["paid"]:
            raise ValueError("Final verification failed")
        self.verified += 1

    async def poll(self, index, rider):
        # Stagger readers. Each rider can handle several offers during a trip.
        await asyncio.sleep(self.a.poll * index / self.a.riders)
        while not self.stop:
            listing = await self.request("poll", f"riders/{rider['id']}/offers", rider, method="GET")
            for offer in listing["offers"]:
                if offer["order_id"] not in self.owners or offer["offer_id"] in self.offers_seen:
                    continue
                self.offers_seen.add(offer["offer_id"])
                self.mark("offered", offer["order_id"])
                probe = len(self.offers_seen) % 25 == 1
                self.spawn(self.handle_offer(rider, offer, probe), "assignment")
            await asyncio.sleep(self.a.poll)

    async def ping(self, rider, angle, radius):
        point = {"lat": NEAR["lat"] + radius * math.cos(angle),
                 "lng": NEAR["lng"] + radius * math.sin(angle)}
        await self.request("ping", f"riders/{rider['id']}/location", rider, json=point)

    async def move(self, rider, angle, radius, phase):
        tick = 1
        while not self.stop:
            await asyncio.sleep(max(0, tick * self.a.interval - phase - self.elapsed()))
            if self.stop:
                return
            await self.ping(rider, angle + tick * .08, radius)
            tick += 1

    def counts(self, at):
        result = {k: sum(t <= at for t in data.values()) for k, data in self.stages.items()}
        result["outstanding"] = result["created"] - result["delivered"]
        return result

    async def run(self):
        actors = await self.request("actors", "eval/actors", json={
            "riders": self.a.riders, "customers": min(100, self.a.orders),
            "restaurants": 1, "rider_capacity": self.a.capacity, "near": NEAR})
        riders, self.customers, self.shop = actors["riders"], actors["customers"], actors["restaurants"][0]
        if len(riders) != self.a.riders or any(r["capacity"] != self.a.capacity for r in riders):
            raise ValueError("Mismatch in requested rider population")
        fleet = [(r, self.random.uniform(0, 2*math.pi), self.random.uniform(.002, .006)) for r in riders]
        async def start_rider(index, args):
            if self.a.stagger:
                await asyncio.sleep(self.a.interval * index / len(fleet))
            await self.ping(*args)
            return time.monotonic()

        started = await asyncio.gather(*(start_rider(i, args) for i, args in enumerate(fleet)))
        self.start = time.monotonic()
        self.spawn(self.generate(), "producer")
        for i, args in enumerate(fleet):
            self.spawn(self.poll(i, args[0]), "poll")
            phase = (self.start - started[i]) if self.a.stagger else 0
            self.spawn(self.move(*args, phase), "ping")
        while self.elapsed() < self.a.duration + self.a.drain:
            if not self.release.is_set() and self.generated and len(self.winners) == self.a.riders * self.a.capacity:
                if len(self.stages["ready"]) == self.a.orders:
                    await asyncio.sleep(1)
                    self.held = self.counts(self.elapsed())
                    self.release.set()
            if self.verified == self.a.orders and self.streams_closed == self.a.streams:
                if self.a.profile != "eval" or self.elapsed() >= self.a.duration:
                    break
            if self.errors:
                break
            await asyncio.sleep(.05)
        self.stop = True
        pending = list(self.tasks)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    def audit(self, db):
        """Replay committed slot mutations in DB sequence, including transient states."""
        counts = collections.Counter()
        held_by = {}
        result = collections.Counter()
        capacities = {r[0]: r[1] for r in db.execute(
            "SELECT id, capacity FROM actors WHERE scope = (SELECT scope FROM actors WHERE id=?)",
            (self.shop["id"],))}
        for rider, order, state in db.execute("""
                SELECT h.rider_id, h.order_id, h.state FROM occupancy h
                JOIN orders o ON o.id = h.order_id WHERE o.restaurant_id=? ORDER BY h.id
                """, (self.shop["id"],)):
            before = held_by.get(order)
            if state == "RESERVED":
                if before:
                    result["simultaneous_reservations"] += 1
                counts[rider] += 1
                held_by[order] = (rider, state)
                if counts[rider] > capacities[rider]:
                    result["capacity_violations"] += 1
            elif state == "OCCUPIED":
                if before != (rider, "RESERVED"):
                    result["bad_conversions"] += 1
                held_by[order] = (rider, state)
                result["conversions"] += 1
            elif state == "FREE" and before and before[0] == rider:
                counts[rider] -= 1
                del held_by[order]
            else:
                result["invalid_releases"] += 1
            result["max_held_per_rider"] = max(result["max_held_per_rider"], counts[rider])
        result["unreleased_slots"] = len(held_by)
        for key in ("capacity_violations", "duplicate_wins", "expired_accepts"):
            result[key] += 0
        seen = set()
        for oid, rid, accepted, completed, issued, expires in db.execute("""
                SELECT a.order_id, a.rider_id, a.accepted, a.completed, f.issued, f.expires
                FROM assignments a JOIN orders o ON o.id=a.order_id
                JOIN offers f ON f.id=a.offer_id AND f.order_id=a.order_id AND f.rider_id=a.rider_id
                WHERE o.restaurant_id=?
                """, (self.shop["id"],)):
            if oid in seen:
                result["duplicate_wins"] += 1
            seen.add(oid)
            if accepted >= expires:
                result["expired_accepts"] += 1
            if not completed or completed < accepted or accepted < issued or self.winners.get(oid) != rid:
                result["assignment_mismatches"] += 1
            self.timing["db_offer_to_accept"].append(accepted - issued)
        if len(seen) != self.a.orders or result["conversions"] != self.a.orders:
            self.errors["incomplete assignment audit"] += 1
        # The precise server interval excludes HTTP round trips and the poll interval.
        status = "(e.body::jsonb->>'status')" if getattr(db,"postgres",False) else "json_extract(e.body,'$.status')"
        for ready_at, first_offer_at in db.execute(f"""
                SELECT min(e.at), min(f.issued) FROM events e
                JOIN orders o ON o.id=e.order_id JOIN offers f ON f.order_id=e.order_id
                WHERE o.restaurant_id=? AND e.kind='status' AND {status}='READY'
                GROUP BY e.order_id
                """, (self.shop["id"],)):
            self.timing["db_ready_to_first_offer"].append(first_offer_at - ready_at)
        if len(self.timing["db_ready_to_first_offer"]) != self.a.orders:
            self.errors["missing READY or first offer history"] += 1
        for key, count in result.items():
            if key not in {"max_held_per_rider", "conversions"} and count:
                self.errors[key] += count
        result["surge_orders"] = db.execute(
            "SELECT count(*) FROM orders WHERE restaurant_id=? AND surge=1",
            (self.shop["id"],)).fetchone()[0]
        result["two_order_routes"] = db.execute("""
            SELECT count(*) FROM (
                SELECT route_id FROM orders WHERE restaurant_id=? AND route_id IS NOT NULL
                GROUP BY route_id HAVING count(*) = 2
            )
        """, (self.shop["id"],)).fetchone()[0]
        return dict(result)

    def report(self):
        end = self.elapsed()
        window = self.counts(self.a.duration)
        if self.a.profile == "eval" and window["ready"] != self.a.orders:
            self.errors["missed READY workload"] += 1
        if self.verified != self.a.orders:
            self.errors["unverified orders"] += self.a.orders - self.verified
        if self.streams_closed != self.a.streams:
            self.errors["missing terminal SSE"] += self.a.streams - self.streams_closed
        if self.a.profile == "saturation" and (
            not self.held or self.held["delivered"] or
            self.held["assigned"] != self.a.capacity * self.a.riders
        ):
            self.errors["did not reach saturation"] += 1
        audit = None
        if self.a.neon_audit and hasattr(self,"shop"):
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from tomato import neon
            with neon.session() as db:
                audit = self.audit(db)
        if self.a.db and hasattr(self, "shop"):
            try:
                db = sqlite3.connect(self.a.db.resolve().as_uri() + "?mode=ro", uri=True)
                try:
                    audit = self.audit(db)
                finally:
                    db.close()
            except (sqlite3.Error, KeyError) as exc:
                self.errors[f"database audit: {type(exc).__name__}"] += 1
        for oid, t in self.stages["offered"].items():
            if oid in self.stages["ready"]:
                self.timing["ready_ack_to_poll_observation"].append(max(0, t - self.stages["ready"][oid]))
        return {
            "verdict": "FAIL" if self.errors else "PASS",
            "finished_utc": datetime.datetime.now(datetime.UTC).isoformat(),
            "host": urlsplit(self.a.base_url).hostname,
            "settings": {k: v for k, v in vars(self.a).items() if k not in {"base_url", "db", "report"}},
            "elapsed_seconds": round(end, 3), "drain_seconds": round(max(0, end - self.a.duration), 3),
            "at_window_end": window, "at_finish": self.counts(end), "held_before_release": self.held,
            "verified_gets": self.verified, "observed_peak": self.peak, "duplicate_probes": self.duplicate_probes,
            "delivered_streams": self.streams_closed, "http_statuses": dict(self.http),
            "timings_ms": {k: quantiles(v) for k, v in sorted(self.timing.items())},
            "db_audit": audit, "errors": dict(self.errors),
        }


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", choices=PROFILES, default="g2")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--capacity", type=int, default=2)
    parser.add_argument("--orders", type=int)
    parser.add_argument("--duration", type=float, help="Seconds to schedule the workload")
    parser.add_argument("--arrival-window", type=float, help="Schedule all creates within the first N seconds")
    parser.add_argument("--drain", type=float, default=60, help="Extra seconds to finish pending work")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--interval", type=float, default=5, help="Movement interval in seconds")
    parser.add_argument("--poll", type=float, default=1, help="Offer poll interval in seconds")
    parser.add_argument("--accept-delay", type=float, default=0)
    parser.add_argument("--trip", type=float, default=1, help="Simulated seconds from pickup to delivery")
    parser.add_argument("--streams", type=int, default=3, help="Sample this many SSE streams")
    backend = parser.add_mutually_exclusive_group()
    backend.add_argument("--db", type=Path, help="Read-only SQLite audit on the server host")
    backend.add_argument("--neon-audit", action="store_true", help="Read-only history audit using DATABASE_URL")
    parser.add_argument("--connections", type=int, default=12, help="HTTP concurrency excluding sampled streams")
    parser.add_argument("--stagger", action="store_true", help="Start riders over one interval, preserving ping cadence")
    parser.add_argument("--http2", action="store_true", help="Use multiplexed requests to a remote HTTPS host")
    parser.add_argument("--report", type=Path, help="Output JSON, defaults to reports/simulation-PROFILE.json")
    a = parser.parse_args()
    orders, duration = PROFILES[a.profile]
    a.orders = orders if a.orders is None else a.orders
    a.duration = duration if a.duration is None else a.duration
    a.streams = min(a.streams, a.orders)
    a.report = a.report or Path("reports") / f"simulation-{a.profile}.json"
    if urlsplit(a.base_url).hostname in ("127.0.0.1", "localhost", "::1"):
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    if not os.getenv("PAYMENT_WEBHOOK_SECRET"):
        parser.error("Set PAYMENT_WEBHOOK_SECRET in the environment.")
    if a.db and not a.db.is_file():
        parser.error("--db must be an existing database")
    if a.neon_audit and not os.getenv("DATABASE_URL"):
        parser.error("Set DATABASE_URL for --neon-audit")
    if not 1 <= a.connections <= 120:
        parser.error("Choose between 1 and 120 connections")
    if a.arrival_window is not None and not 0 < a.arrival_window <= a.duration:
        parser.error("Arrival window must be positive and no longer than the run")
    if a.report.suffix.lower() != ".json":
        parser.error("--report must name a JSON file")
    if any(isinstance(v, float) and not math.isfinite(v) for v in vars(a).values()):
        parser.error("Timings must be finite")
    if min(a.riders, a.capacity, a.orders, a.duration, a.interval, a.poll, a.drain) <= 0:
        parser.error("Use positive counts and intervals")
    if min(a.streams, a.accept_delay, a.trip) < 0 or a.streams > 10:
        parser.error("Choose 0–10 streams and nonnegative delays")
    if a.profile == "saturation" and a.orders <= a.riders * a.capacity:
        parser.error("Saturation needs more orders than slots")
    return a


async def main():
    a = parse_args()
    limits = httpx.Limits(max_connections=a.connections + a.streams, max_keepalive_connections=a.connections + a.streams)
    async with httpx.AsyncClient(base_url=a.base_url.rstrip("/"), timeout=20, limits=limits, http2=a.http2,
                                 trust_env=False) as client:
        sim = Simulation(a, client)
        try:
            await sim.run()
        except Exception as exc:
            sim.errors[f"setup: {type(exc).__name__}"] += 1
        report = sim.report()
    a.report.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(report, indent=2)
    a.report.write_text(body + "\n", encoding="utf-8")
    print(body)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

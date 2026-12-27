"""HTTP adapters. Domain writes and their outbox records share one transaction."""
import asyncio
from contextlib import asynccontextmanager, contextmanager
import json
from pathlib import Path
import os
from queue import Queue
import sqlite3
import threading
import time

from anyio import from_thread
from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from . import auth, dispatch, models as m, orders, support as ai
from .db import connect, emit, fail, initialize, snapshot, uid, write

CLOUD = os.getenv("TOMATO_CLOUD", "").lower() == "true"
if CLOUD:
    from . import cloud, neon


@asynccontextmanager
async def lifespan(app):
    auth.validate_settings()
    if CLOUD:
        if not os.getenv("DATABASE_URL"):
            raise RuntimeError("Connect the production Neon database before starting.")
        yield
        return
    if os.getenv("VERCEL_ENV") == "production":
        raise RuntimeError("Enable TOMATO_CLOUD on Vercel. Local database files cannot be shared there.")
    initialize()
    stop = threading.Event()
    count = int(os.getenv("WORKERS", "2"))
    if not 1 <= count <= 8:
        raise ValueError("Use between one and eight worker loops.")
    workers = [threading.Thread(target=dispatch.run, args=(stop,), daemon=True, name=f"dispatch-{i}")
               for i in range(count)]
    # Keep one exclusive API writer and a bounded set of readers. Each worker
    # still has its own DB connection and competes for the real database lock.
    app.state.readers, app.state.writers = Queue(), Queue()
    for _ in range(6):
        app.state.readers.put(connect(pooled=True))
    app.state.writers.put(connect(pooled=True))
    app.state.workers = workers
    for worker in workers:
        worker.start()
    try:
        yield
    finally:
        stop.set()
        for worker in workers:
            worker.join(timeout=10)
        for pool in (app.state.readers, app.state.writers):
            while not pool.empty():
                pool.get_nowait().close()


app = FastAPI(title="Tomato Live", version="1.0.0", lifespan=lifespan,
              description="""Create demo actors together, then authorize with a returned JWT.
The menu uses integer paise. A signed payment permits restaurant acceptance.
READY queues dispatch. Poll offers, accept and use rider credentials for pickup and delivery.
For tracking, use a streaming HTTP client with the customer's Authorization header.""",
              responses={code: {"model": m.Error} for code in (400,401,403,404,409,422,429,503)})


def error(code, detail, headers=None):
    return JSONResponse({"error": {**detail, "request_id": uid()}}, status_code=code, headers=headers)


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    detail = exc.detail if isinstance(exc.detail, dict) else dict(code="HTTP_ERROR", message=str(exc.detail))
    return error(exc.status_code, detail, exc.headers)


@app.exception_handler(RequestValidationError)
async def validation(request, exc):
    problem = exc.errors()[0]
    field = ".".join(map(str, problem["loc"]))
    return error(422, dict(code="INVALID_INPUT", message=f"{field}: {problem['msg']}"))


@app.exception_handler(sqlite3.OperationalError)
async def storage_error(request, exc):
    return error(503, dict(code="STORE_UNAVAILABLE", message="Storage unavailable. Retry shortly."))


@app.exception_handler(Exception)
async def general_error(request, exc):
    return error(500, dict(code="INTERNAL_ERROR", message="Unexpected server error."))


class BodyLimit:
    """Bound bytes for both normal and chunked HTTP requests, without buffering SSE."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        size = 0

        async def bounded():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > 65536:
                fail(413, "BODY_TOO_LARGE", "Maximum body size is 64 KiB.")
            return message

        await self.app(scope, bounded, send)


app.add_middleware(BodyLimit)
app.mount("/ui", StaticFiles(directory=Path(__file__).with_name("ui")), name="ui")


async def signed_request(request: Request, signature: str = Header(alias="X-Signature")):
    auth.limit(("provider", "webhook"), 3000)
    auth.verify_signature(await request.body(), signature)


@contextmanager
def database(mutate=False):
    if CLOUD:
        with neon.session(mutate) as db:
            yield db
        return
    pool = app.state.writers if mutate else app.state.readers
    db = pool.get()
    try:
        if mutate:
            with write(db):
                yield db
        else:
            db.execute("BEGIN")
            yield db
    finally:
        db.rollback()
        pool.put(db)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).with_name("index.html"), media_type="text/html")


@app.get("/health", tags=["Service"])
def health():
    """Cloud metrics include global lag, active lag and idle dispatches awaiting a rider."""
    with database() as db:
        if CLOUD:
            alive = "queue"
            metrics = cloud.queue_health(db, time.time())
        else:
            due = db.execute("SELECT min(due) FROM jobs").fetchone()[0]
            lag = max(0, time.time() - due) if due else 0
            alive = sum(w.is_alive() for w in app.state.workers)
            if not alive or lag > 30:
                fail(503, "WORKER_UNAVAILABLE", "No active worker or dispatch queue is overdue.")
            metrics = {"oldest_due_seconds": round(lag, 2)}
    return {"ok": True, "workers": alive, "storage": "neon" if CLOUD else "sqlite",
            "evaluation": os.getenv("ENABLE_EVAL_ACTORS","").lower() == "true", **metrics}


@app.post("/api/eval/actors", response_model=m.Actors, tags=["Evaluation"])
def seed(body: m.Seed, request: Request):
    """Create one isolated test fleet. Send the first rider ping to go online."""
    if os.getenv("ENABLE_EVAL_ACTORS","").lower() != "true":
        fail(404, "DISABLED", "Evaluation mode is disabled.")
    auth.limit(("seed", request.client.host if request.client else "unknown"), 30)
    with database(True) as db:
        return orders.seed(db, body)


@app.get("/api/menu", tags=["Orders"])
def menu():
    return {"currency": "INR", "unit": "paise", "prices": orders.MENU}


@app.post("/api/orders", response_model=m.Order, status_code=201, tags=["Orders"])
def create(body: m.Create, key: str = Header(alias="Idempotency-Key"), user=Depends(auth.actor)):
    """Retry with the same JWT identity, key and body to receive the original order."""
    with database(True) as db:
        return orders.create(db, user, body, key)


@app.get("/api/orders/{id}", response_model=m.Order, tags=["Orders"])
def get_order(id: str, user=Depends(auth.actor)):
    with database() as db:
        orders.authorized(db, user, id)
        return snapshot(db, id)


@app.post("/api/orders/{id}/status", response_model=m.Order, tags=["Orders"])
def status(id: str, body: m.Transition, user=Depends(auth.actor)):
    """Paid orders can be ACCEPTED then READY by the restaurant. Assigned rider handles pickup and delivery."""
    with database(True) as db:
        result = orders.transition(db, user, id, body.status)
    if CLOUD and body.status == "READY":
        # The order and durable job have committed. Send a wakeup only.
        # If publishing is interrupted, the rider inbox repairs overdue wakeups.
        try:
            from_thread.run(cloud.signal, id, "ready")
        except Exception:
            cloud.log.warning("Wakeup failed. The durable READY job remains pending.")
    return result


@app.post("/api/payments/webhook", tags=["Orders"], dependencies=[Depends(signed_request)])
def payment(body: m.Payment):
    """t=unix_seconds,v1=hex HMAC-SHA256 over timestamp + period + unchanged raw JSON. Window ±300s."""
    with database(True) as db:
        return orders.pay(db, body)


@app.post("/api/riders/{id}/location", tags=["Riders"])
def ping(id: str, body: m.Point, user=Depends(auth.actor)):
    """Ping every 5 s. Eligibility ends at 60 s of silence."""
    auth.require(user, "rider", id)
    with database(True) as db:
        dispatch.lock_rider(db, id)
        now = time.time()
        db.execute("""INSERT INTO locations(rider_id,lat,lng,seen) VALUES(?,?,?,?)
                      ON CONFLICT(rider_id) DO UPDATE SET lat=excluded.lat,lng=excluded.lng,seen=excluded.seen""",
                   (id, body.lat, body.lng, now))
        for row in db.execute("SELECT id FROM orders WHERE rider_id=? AND status IN ('READY','PICKED_UP')", (id,)):
            emit(db, row["id"], "location")
        return {"id": id, "seen": now, "online": True}


@app.get("/api/riders/{id}/offers", response_model=m.Inbox, tags=["Riders"])
def offers(id: str, user=Depends(auth.actor)):
    auth.require(user, "rider", id)
    with (neon.connection() if CLOUD else database()) as db:
        rows = db.execute("""SELECT id AS offer_id,order_id FROM offers
                          WHERE rider_id=? AND status='PENDING' AND expires>? ORDER BY issued""", (id, time.time()))
        result = {"offers": [dict(row) for row in rows]}
        overdue = cloud.delayed_jobs(db, user["scope"]) if CLOUD and cloud.should_check(user["scope"]) else []
    if overdue:
        from_thread.run(cloud.recover, overdue)
    return result


@app.post("/api/riders/{id}/offers/{offerId}/accept", response_model=m.Order, tags=["Riders"])
def accept(id: str, offerId: str, user=Depends(auth.actor)):
    """Accept once before the 30 s deadline. The rider must still be online."""
    auth.require(user, "rider", id)
    with database(True) as db:
        oid = dispatch.accept(db, id, offerId)
        return emit(db, oid, "assignment")


@app.post("/api/support/ask", tags=["Support"])
def support(body: m.Ask, user=Depends(auth.actor)):
    """Ask where your order is or why it's late. A local intent model invokes scoped tools."""
    auth.require(user, "customer")
    with database(True) as db:
        if CLOUD:
            # One shared sliding window across serverless instances.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?,3))", (user["sub"],))
            since = time.time() - 60
            recent = db.execute("""SELECT count(*),min(l.at) FROM support_log l
                                JOIN orders o ON o.id=l.order_id WHERE o.customer_id=? AND l.at>?""",
                                (user["sub"], since)).fetchone()
            if recent[0] >= 30:
                raise HTTPException(429, {"code":"RATE_LIMITED","message":"Retry after the indicated interval."},
                                    headers={"Retry-After": str(max(1,int(recent[1]-since)+1))})
            db.execute("SELECT id FROM orders WHERE id=? FOR SHARE", (body.order_id,))
        row = orders.authorized(db, user, body.order_id)
        result = ai.ask(body.question, lambda: snapshot(db, body.order_id), lambda: orders.evidence(db, row))
        db.execute("INSERT INTO support_log(order_id,reason,tools,at) VALUES (?,?,?,?)",
                   (body.order_id,result["reason"],json.dumps(result["tool_calls"]),time.time()))
        return result


@app.get("/api/admin/delays", tags=["Support"])
def ops(user=Depends(auth.actor)):
    """Operator view of up to 200 active orders and their evidence-based delay labels."""
    auth.require(user, "admin")
    with database() as db:
        result = []
        for row in db.execute("""SELECT * FROM orders WHERE status NOT IN ('DELIVERED','CANCELLED')
                               ORDER BY created DESC LIMIT 200"""):
            facts = orders.evidence(db, row)
            reason = ai.classify(snapshot(db, row["id"]), facts)
            result.append(dict(order_id=row["id"], status=row["status"], reason=reason, evidence=facts))
        return {"orders": result}


def frame(seq, kind, data, at):
    payload = json.dumps({**data, "event_at": at}, separators=(",", ":"))
    return f"id: {seq}\nevent: {kind}\ndata: {payload}\n\n"


def read_changes(order_id, cursor, check_stale):
    # Never hold a Neon connection across an SSE client write or a sleep.
    with database() as db:
        rows = db.execute("""SELECT * FROM events WHERE order_id=? AND id>? ORDER BY id LIMIT 100""",
                          (order_id, cursor)).fetchall()
        data = snapshot(db, order_id) if check_stale and not rows else None
    return rows, data


async def stream(order_id, cursor, initial, expires):
    """A new connection receives a consistent snapshot. Resume replays committed events by ID."""
    heartbeat = time.monotonic()
    if initial:
        yield frame(cursor, "snapshot", initial, time.time())
        if initial["status"] in ("CANCELLED","DELIVERED"):
            return
    last = initial
    while time.time() < expires:
        check = last and last.get("rider") and time.time() - last["last_seen"] >= 60
        rows, observed = await asyncio.to_thread(read_changes, order_id, cursor, check)
        for row in rows:
            cursor = row["id"]
            last = json.loads(row["body"])
            yield frame(cursor, row["kind"], last, row["at"])
            heartbeat = time.monotonic()
            if last["status"] in ("DELIVERED","CANCELLED"):
                return
        if observed and observed["stale"]:
            last = observed
            yield frame(cursor, "stale", observed, time.time())
        if time.monotonic() - heartbeat >= 10:
            yield ": heartbeat\n\n"
            heartbeat = time.monotonic()
        if len(rows) < 100:
            await asyncio.sleep(0.25 if CLOUD else 0.2)


@app.get("/api/orders/{id}/track", response_class=StreamingResponse, tags=["Tracking"],
         responses={200: {"content": {"text/event-stream": {"schema": {"type":"string"}}}}})
def track(id: str, last: int | None = Header(None, alias="Last-Event-ID", ge=0, le=2**63-1),
          user=Depends(auth.actor)):
    """Customer-only SSE. Send Last-Event-ID to resume. Each data field contains the order snapshot and event_at."""
    auth.require(user, "customer")
    with database() as db:
        orders.authorized(db, user, id)
        latest = db.execute("SELECT max(id) FROM events WHERE order_id=?", (id,)).fetchone()[0]
        known = last and db.execute("SELECT 1 FROM events WHERE order_id=? AND id=?", (id,last)).fetchone()
        if known and last < latest:
            cursor, first = last, None
        else:
            cursor, first = latest, snapshot(db, id)
    return StreamingResponse(stream(id,cursor,first,user["exp"]), media_type="text/event-stream",
                             headers={"Cache-Control":"no-cache, no-transform", "X-Accel-Buffering":"no"})

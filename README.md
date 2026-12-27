# Tomato Live

**Live order dispatch, rider tracking and order support** · India AI Open 2026 · Round 2 · Software Engineer (Backend) · Build

Tomato Live answers a practical question for a busy restaurant. **Who can pick up this order right now?** When the kitchen finishes a paid order, the system offers it to the nearest online rider with room to carry it. That space is reserved for 30 seconds. If the rider misses the offer, the next eligible rider gets a chance. Two riders cannot claim the same order.

The customer can follow the rider, see when the food should arrive and ask what happened if it is late. The restaurant, rider and customer all see updates from the same order record.

**[Open the food delivery simulator](https://tomato-live-backend-lilac.vercel.app/)** · [API docs](https://tomato-live-backend-lilac.vercel.app/docs) · [OpenAPI JSON](https://tomato-live-backend-lilac.vercel.app/openapi.json) · [Health](https://tomato-live-backend-lilac.vercel.app/health)

[Public repository](https://github.com/Immortal-CyberGuy/tomato-live-backend) · [Architecture and data model](ARCHITECTURE.md) · [API contract](#api-contract) · [Test evidence](#test-evidence) · [Feature checklist](#feature-checklist) · [AI usage log](#ai-usage-log) · [Submission](#submission)

## Run the demo

You can take each step yourself or choose **Play full demo** to watch the whole delivery. Keep the tab open while the browser plays the customer, restaurant and riders. The browser calls the working order API using simulated people, locations and payment. **No money changes hands and no food is ordered.**

| Stage | What to do | What happens |
|---|---|---|
| 1. Order | Choose **Place demo order** for a ₹129 Margherita pizza from Forno Pizza. | The browser orders one `meal` and sends a signed mock payment. The restaurant can accept only after payment succeeds. |
| 2. Kitchen | Mark the pizza ready. | The kitchen sends READY. A background worker checks nearby riders and sends an offer. The browser accepts for the selected rider. |
| 3. Rider match | Compare Ravi’s and Maya’s distances to the restaurant. Send the rider to collect the pizza. | Both riders are available in this example. Ravi is closer, so he gets the first offer. The rider travels to Forno Pizza for pickup. |
| 4. On the way | Start the accelerated delivery. Follow the scooter and estimated arrival time. Pause or resume the ride to inspect an update. | The simulated rider sends new positions. The server recalculates the time remaining and sends updates to the customer. |
| 5. Delivered | Open **Activity** to review the order. Return to the first step to run another delivery. | The order closes, location sharing ends and the rider has room for another order. |

After placing the order, choose **Ask about this order** and try **Where is my order?** or **Why is it late?** Open **How was this checked?** to see the records the assistant consulted. An order inside its promised window can correctly return `NOT_LATE`. The assistant cannot infer traffic or a kitchen problem from a missing signal.

**How it works** explains the five stages. Close the guide when you're ready to continue. **Live updates** means the customer is receiving server-sent events (SSE). **Checking for updates** means the browser uses order requests during an active step while the stream is unavailable. The map is an illustration. It shows a sped-up trip, and the arrival estimate uses the distances in the rider's reported positions.

### Interface and credits

The [simulator page](tomato/index.html) uses local [styles](tomato/ui/demo.css) and [browser logic](tomato/ui/demo.js). The [city map](tomato/ui/city.svg), [pizzeria](tomato/ui/restaurant.svg), [scooter](tomato/ui/rider.svg) and [home](tomato/ui/home.svg) are custom illustrations. The [pizza photo](tomato/ui/margherita.webp) comes from [Unsplash](https://images.unsplash.com/photo-1574071318508-1cdbab80d002). [DM Sans](tomato/ui/dm-sans.woff2) is bundled under the [SIL Open Font License 1.1](tomato/ui/OFL.txt).

### Backend verification

The public app runs on Vercel with Neon and a private Vercel Queues worker. The [live API checks](evidence/live-flow.json) cover all four roles, signed payments, offer expiry and handoff, five simultaneous acceptance attempts, support, offline recovery and all three bonuses. In the [recorded public workload](evidence/live-final.json), 100 moving riders delivered all 300 orders by the 120-second cutoff. New orders arrived over the first 110 seconds. The Neon audit found zero double assignments, capacity breaches, expired acceptances or unreleased slots. The 95th percentile from READY to first offer was 218 ms.

The local backend suite passed 36 tests with wall-clock checks enabled. The [300-order rehearsal](evidence/eval.json) recorded 300 deliveries within the 120-second window, zero double assignments and zero capacity violations. See [browser checks](#browser-checks) to test the guided and automatic modes independently.

## Local setup

Use **Python 3.12** with SQLite R*Tree support. No model API key, external payment provider or separate queue server is needed. Run commands from the repository root.

```sh
git clone https://github.com/Immortal-CyberGuy/tomato-live-backend.git
cd tomato-live-backend
python -m venv .venv
```

Activate the virtual environment in each terminal. On Windows PowerShell use `.\.venv\Scripts\Activate.ps1`. On macOS or Linux use `source .venv/bin/activate`. If activation is unavailable, use the environment’s Python executable directly.

```sh
python -m pip install -r requirements.txt
python init_demo.py
python -m tomato
```

Run `init_demo.py` **once** on a fresh checkout. It creates a local `.env` with a random JWT key, the public mock webhook fixture and actor creation enabled. It refuses to overwrite an existing file. Startup initializes the database and starts the API and dispatch workers. Use Ctrl+C to stop. Restart with `python -m tomato`.

Open the [local simulator](http://127.0.0.1:8000/) and follow the [five stages](#run-the-demo). The [local health check](http://127.0.0.1:8000/health) should report `ok: true`, at least one worker and `evaluation: true`. The [local API docs](http://127.0.0.1:8000/docs) and [schema](http://127.0.0.1:8000/openapi.json) cover the same calls the demo makes.

The demo uses browser Web Crypto. Open it on localhost, 127.0.0.1 or HTTPS. The named mock fixture is public to every competitor. Use **synthetic data only**. Never use that value for JWTs, a real provider or real transactions.

### Configuration

[.env.example](.env.example) lists the local settings. To configure manually, copy it to `.env` and fill in the values. Keep the file and any real keys outside Git. Existing process environment variables take precedence.

| Variable | Local use |
|---|---|
| `JWT_SECRET` | Private, independent signing key of at least 32 characters. The initializer generates 32 random bytes encoded as hex. |
| `PAYMENT_WEBHOOK_SECRET` | The contest evaluator and browser demo expect the designated mock fixture `whsec_aiopen_r2_test`. |
| `ENABLE_EVAL_ACTORS` | Set `true` on the isolated demo and evaluation deployments. The example defaults to `false`. |
| `TOMATO_DB` | Persistent SQLite file, default `data/tomato.db`. Use a writable local filesystem shared by the process and its workers. |
| `WORKERS` | Number of background dispatch threads, 1–8, default 2. Run a single API process for the local profile. |
| `DISPATCH_RADIUS_M` | Base pickup radius in metres, default 5000. |
| `SURGE_ENABLED`, `BATCH_ENABLED` | Defaults are `true`. Restart after changing flags. |
| `HOST`, `PORT` | Default `127.0.0.1` and `8000`. Set an explicit bind address for a container. |

An optional [Dockerfile](Dockerfile) and [Compose file](compose.yaml) describe a single-host deployment. With Docker running and `.env` populated, run `docker compose up --build` instead of the Python server. Compose maps the configured loopback port to the container and persists the database in the `orders` volume. The evidence below comes from the local Python service.

### Cloud deployment

Vercel serves [the FastAPI entry point](app.py) in `iad1`. Vercel Queues discovers the private [worker](worker.py) through [pyproject.toml](pyproject.toml). The Vercel Neon integration supplies `DATABASE_URL`. No local PostgreSQL installation is required.

For a new deployment, link a dedicated Vercel project with the local CLI and provision a free Neon database in the same region for production. Configure `TOMATO_CLOUD=true`, `ENABLE_EVAL_ACTORS=true`, a private randomly generated `JWT_SECRET` and the organizer's synthetic `PAYMENT_WEBHOOK_SECRET`. Run `vercel env run --environment production -- python -m tomato.neon` in the activated environment to initialize the schema. Run `vercel deploy --prod` from the repository root. Check `/health` for `storage=neon`, `workers=queue` and `evaluation=true`, then verify an actual delivery. Never share the production environment file.

For a standalone end-to-end check on this project's public demo, set the mock webhook fixture in your process environment and run `python scripts/verify_live.py`. Allow about two minutes for real deadlines. The operator-only check is optional and requires a private, short-lived JWT. No production tokens are distributed in this repo.

## Test logins

Use fresh JWTs from a single evaluation call. There are no shared passwords. In Swagger UI select **Authorize** and paste the raw token for the actor currently performing the action. In HTTP requests send `Authorization: Bearer <token>`. Tokens expire after 24 hours.

**Evaluator hook** · `POST /api/eval/actors` accepts counts, a geographic origin and rider capacity. An example request follows.

```json
{
  "riders": 2,
  "restaurants": 1,
  "customers": 2,
  "near": {"lat": 12.9716, "lng": 77.5946},
  "rider_capacity": 2
}
```

The service generates real IDs and tokens in this response shape. The strings below are placeholders.

```json
{
  "riders": [{"id":"r1","token":"<rider1>","capacity":2},{"id":"r2","token":"<rider2>","capacity":2}],
  "restaurants": [{"id":"s1","token":"<restaurant>"}],
  "customers": [{"id":"c1","token":"<customer1>"},{"id":"c2","token":"<customer2>"}]
}
```

Each call creates an isolated group. A rider becomes eligible after a location ping. Seeded restaurant and customer coordinates start at `near`. Use the second customer to test unauthorized access.

| Role | How to sign in | Permitted actions |
|---|---|---|
| Customer | Use a customer token from the hook. | Create, read, track and ask about own orders. Cancel while PLACED. |
| Restaurant | Use the restaurant token. | Read its orders, accept after verified payment, mark ready, cancel before pickup. |
| Rider | Use the rider token. | Send own pings, see and accept own offers, read assigned orders, pick up and deliver them. |
| Admin | Run `python -m tomato admin-token` in a trusted terminal with the same environment as the server. | Read orders, inspect active delays at `GET /api/admin/delays` and cancel before pickup. Keep the generated token private. |

## API contract

Use `https://tomato-live-backend-lilac.vercel.app` for the public demo or `http://127.0.0.1:8000` for a local service. Send JSON with `Content-Type: application/json`. Replace each `:id` with the appropriate order or rider ID. The `{id}` spelling in OpenAPI is the same path parameter. The dashboard fixes the endpoints, test hooks, header names and required order fields. Other payload details, thresholds and cancellation choices below describe this implementation.

| Method and path | Input and result |
|---|---|
| `GET /docs` | Interactive OpenAPI documentation. |
| `POST /api/eval/actors` | Provision the test actors above. Enabled via environment flag. |
| `GET /api/menu` | Current price per SKU in integer paise. One meal costs 12900, one side 4900 and a drink 2900. |
| `POST /api/orders` | Customer JWT and required `Idempotency-Key`. Use the creation body below. Returns a 201 order with top-level `id`, `status`, `total` and tracking fields. |
| `GET /api/orders/:id` | Retrieve the persisted order. Owner, its restaurant, assigned rider or admin only. |
| `POST /api/payments/webhook` | The signed payment event below marks the order paid. The restaurant accepts separately. |
| `POST /api/orders/:id/status` | Send `{"status":"ACCEPTED"}`, then `{"status":"READY"}` as restaurant. The assigned rider advances to `PICKED_UP`, then `DELIVERED`. |
| `POST /api/riders/:id/location` | Send `{"lat":12.9717,"lng":77.5947}` every 5 seconds with that rider's token. |
| `GET /api/riders/:id/offers` | Returns `{"offers":[{"offer_id":"of1","order_id":"o1"}]}` for a pending offer, or `{"offers":[]}`. |
| `POST /api/riders/:id/offers/:offerId/accept` | Use `offer_id` in the path and the recipient's JWT. An empty body is sufficient. The order stays READY until pickup. |
| `GET /api/orders/:id/track` | Customer-only `text/event-stream` with status, rider location, freshness and ETA. |
| `POST /api/support/ask` | Customer submits `{"order_id":"o1","question":"why is it late?"}`. The response includes `answer`, `status`, `eta_seconds`, `reason` and `tool_calls`. |
| `GET /api/admin/delays` | Operator view of up to 200 active orders with current evidence and delay labels. |
| `GET /health` | Worker count, age of oldest due job and evaluation flag. |

### Walk one order through the API

1. Seed the actors above. Ping R1 near the restaurant and R2 farther away but within 5 km. Keep both fresh, especially when testing the offer timeout.
2. Send the following order body with the actual restaurant ID and `Idempotency-Key: demo-001`. Retry it under the same customer and key. The original creation response and ID must repeat, even after subsequent state changes. Different input under that key must return 409. A different customer can use that key independently.

```json
{
  "restaurant_id": "s1",
  "items": [{"sku":"meal","quantity":1}],
  "dropoff": {"lat":12.974,"lng":77.599}
}
```

3. Start tracking from a second terminal using the actual customer token and order ID. On Windows use `curl.exe` for this command. Leave it running while changing status. The first event is a snapshot. Reconnect with a previous event's `Last-Event-ID` to resume. The stream posts heartbeat comments during quiet periods and closes after the terminal event.

```sh
curl -N -H "Authorization: Bearer <customer-token>" "http://127.0.0.1:8000/api/orders/<order-id>/track"
```

4. Try restaurant acceptance before paying. Expect a conflict and unchanged PLACED order. Then call the payment helper with the returned ID and exact total. For a one-meal order the command is `python scripts/pay.py <order-id> 12900`. For a remote synthetic host append `--base-url <https-origin>` and supply its mock webhook setting in the environment. The helper loads local `.env` only for loopback destinations.
5. Set ACCEPTED and READY. Poll R1’s offers. For the timeout case, wait 30 seconds without accepting, keep both riders pinging, verify R1 can no longer accept and poll R2 for a new offer. Otherwise accept R1’s live offer.
6. Confirm assignment via GET. Post PICKED_UP as the winning rider. Move the rider closer with a fresh ping, compare the stream and GET, then ask **Where is my order?** and **Why is it late?** as the owner. Another customer's read, stream and question must fail.
7. Mark DELIVERED and check ETA zero, a closed stream and no rider coordinates. In another run try cancellation via `{"status":"CANCELLED"}`. It releases pending work and matching slots. Terminal orders cannot be reopened. The mock stores payment history without simulating refunds.

**Payment test hook** · A provider must sign the exact transmitted bytes. This example uses a placeholder ID.

```json
{"id":"evt_1","type":"payment.succeeded","data":{"order_id":"o1","amount":12900}}
```

```text
X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>
```

The input is the timestamp text, one period and the raw request bytes. The allowed time skew is ±300 seconds. Test a changed byte, a wrong amount and a replay. A repeat event ID or another success for the same order cannot settle it twice. See [the signing helper](scripts/simulate.py) and [verification](tomato/auth.py).

**Error contract** · API failures use a stable envelope. Common codes are 401 for invalid credentials, 403 for denied operations, 404 for absent or concealed resources, 409 for conflicts, 422 for invalid fields and 429 for rate limiting. Unrecognized request fields are rejected.

```json
{"error":{"code":"PAYMENT_REQUIRED","message":"Verified payment is required.","request_id":"<generated-id>"}}
```

## Tests and workloads

### Automated tests

Run these against an isolated local test database. The suite starts its own test server. The wall-clock case requires just over one minute. Without the flag, one test is deliberately skipped.

```powershell
$env:TOMATO_LONG_TESTS = "1"
python -m unittest discover -s tests -v
```

In a POSIX shell use `TOMATO_LONG_TESTS=1 python -m unittest discover -s tests -v`.

| Suite | Cases | Coverage |
|---|---:|---|
| [Dispatch integration tests](tests/test_dispatch.py) | 12 | Concurrent workers and last-slot contention, eight simultaneous accepts, cancellation race, timeout under a lock, exact deadline, freshness and distance, surge, paired routes, recovery after process termination |
| [HTTP tests](tests/test_http.py) | 7 | OpenAPI, role and ownership checks, duplicate requests, payment races, stream resume and ETA, ops, throttling, restart, actual 30-second expiry and 60-second silence |
| [Support tests](tests/test_support.py) | 14 | Question routing, false claims, status changes, explanation labels, missing evidence, privacy, terminal states and tool failure |
| [Managed queue tests](tests/test_queue.py) | 3 | Targeted dispatch, duplicate notifications, missed publication and scoped recovery |
| **Full run** | **36** | **All passed locally with the flag set** |

### Browser checks

Start the local service separately. The [browser test](scripts/check-browser.mjs) needs Chrome or Chromium and Node 20.12 with WebSocket support. Set `CHROME` to the browser executable if it is installed elsewhere. Each command starts an isolated headless browser profile and creates a new synthetic order.

```sh
node --experimental-websocket scripts/check-browser.mjs
node --experimental-websocket scripts/check-browser.mjs --auto
```

- **Guided mode** checks that the kitchen waits for input, the nearer rider appears first with both distances, pickup and tracking progress, and support consults the order record. It also checks the layout at a 390 px mobile width.
- **Automatic mode** uses **Play full demo**. It pauses during delivery, checks that the scooter stays still and resumes the trip.
- **Both modes** use pointer clicks, check movement and at least ten tracking events, wait for delivery, return to the order screen and check for browser exceptions. Screenshots go to `reports/`.

To target the public deployment, insert `https://tomato-live-backend-lilac.vercel.app/` after the script name and before the optional `--auto` flag.

### Simulator

Start `python -m tomato` first. Run the following in a second activated terminal, one profile at a time. Each invocation creates independent actors. Use `--db` only when it points to the actual local SQLite file used by this running server.

```sh
python scripts/simulate.py --profile g2 --db data/tomato.db
python scripts/simulate.py --profile eval --db data/tomato.db
python scripts/simulate.py --profile saturation --db data/tomato.db
```

For a quick smoke test, run `python scripts/simulate.py --profile g2 --orders 10 --riders 5 --duration 5`. For a deployment you operate use `--base-url <https-origin>` with the correct mock value in the environment. Omit `--db` for remote HTTP-only checks. See `python scripts/simulate.py --help` for seed, counts, duration, polling, trip, capacity, movement, streams and report options.

[The simulator](scripts/simulate.py) uses only HTTP for mutations. It creates real orders, signs payments, prepares orders, moves riders every five seconds, polls offers, races duplicate accepts, drives pickup and delivery and verifies final GETs. By default it uses seed 42, one-second trips, one-second polling and three sampled SSE streams. A separate drain period permits queued work to finish. It reports counts at the exact load window and again at completion in `reports/simulation-<profile>.json`.

The optional read-only SQLite or Neon audit replays slot reservations, conversions and releases in recorded sequence. It checks the assignment against its offer and rider, expiry, peak usage, final release and client-observed winners. This catches transient capacity errors that a final-state query could miss. HTTP-only checks have less visibility into internal history.

## Test evidence

Local measurements on 22 December 2026 IST. All profiles used 100 moving riders with two slots each. These are reproducible exercises of the published workload. The organizer’s private test suite may behave differently.

| Report | Orders and window | READY at cutoff | Delivered at cutoff | Verified final orders | Verdict |
|---|---|---:|---:|---:|---|
| [First attempt](evidence/first-attempt.json) | 300 in 120 s | 289 | 263 | 300 | Failed the READY target |
| [Evaluator rehearsal](evidence/eval.json) | 300 in 120 s | 300 | 300 | 300 | Passed |
| [G2 simulator](evidence/g2.json) | 200 in 40 s | 200 | 197 | 200 | Passed after 1.015 s of drain |
| [Saturation](evidence/saturation.json) | 300 in 20 s | 300 | 0 | 300 | Passed after holding and releasing 200 slots |

- **Correctness.** The successful evaluation run recorded 300 assignment conversions, peak occupancy two, zero duplicate wins, zero capacity violations, zero expired accepts and zero unreleased slots. The 12 deliberate duplicate acceptance races produced 12 conflicts. No 429s or 5xx responses appeared in that run.
- **Dispatch latency.** Server-side READY to first offer was 25.48 ms at p50, 54.04 ms at p95 and 65.98 ms maximum. The client’s READY acknowledgement to observing the offer via polling was 1,031 ms at p95. These measure different intervals.
- **Tracking.** The evaluation run received 2,400 pings. Ping requests took 985 ms at p95. All three sampled streams reached delivery. The 25 sampled SSE events had 202.42 ms p95 lag. These measurements do not establish performance for 300 simultaneous streams.
- **Capacity.** One hundred riders with capacity two can carry 200 orders at once. The saturation run intentionally held all 200 before allowing pickup, while 100 waited. All 300 eventually finished with zero capacity violations. First-offer p95 rose to 8.4 s during the deliberate hold.
- **Scale.** The one-city brief describes 50,000 orders per day, roughly 0.58 per second averaged over a day. The 120-second exercise drives 2.5 orders per second. The prototype's local measurements cover this specific workload. A sustained city-scale run remains a separate exercise.

### Public verification on Vercel and Neon

Use the simulator only on infrastructure you control. This example uses a linked deployment, the installed Vercel CLI and the activated repository virtual environment. Set `PAYMENT_WEBHOOK_SECRET` to the contest fixture in the current shell. A protected value may be unavailable through `vercel env run`. The Neon audit is read-only and restricted to the run's restaurant. Omit the CLI wrapper and `--neon-audit` to perform HTTP-only checks.

```sh
vercel env run --environment production -- python scripts/simulate.py --base-url https://tomato-live-backend-lilac.vercel.app --profile eval --connections 80 --http2 --stagger --poll 2 --arrival-window 110 --neon-audit
```

- [First remote attempt](evidence/live-first-attempt.json) stopped after a failed acceptance and 137 READY responses. The simulator observed large end-to-end delays with 80 connections, aligned ping bursts and one-second inbox polling. A sample of 1,500 Vercel invocations had a 100 ms p95 function duration. That measurement excludes client queuing and network latency.
- [Remote rerun](evidence/live-eval.json) used HTTP/2, staggered starts, two-second offer polling and the same 100 riders, five-second pings, 300 orders and 120-second window. At cutoff it had 300 READY, 299 assigned and 292 delivered. All 300 completed at 122.812 s. Server-side time to first offer had a median of 110.9 ms and p95 of 2,194.46 ms. The Neon audit recorded 300 conversions, 106 two-order routes, peak occupancy two and zero expired wins, duplicate assignments, capacity violations or unreleased slots.
- [Remote G2](evidence/live-g2.json) verified all 200 orders with 100 riders in 53.984 s, including 13.984 s to finish after the shorter arrival window. The heavier arrival rate exposed longer waits at one restaurant. The implementation subsequently narrowed lock scope and changed targeted workers to wait for a busy pickup.
- [Final public run](evidence/live-final.json) used the command above on the deployed code from [c6f3ea4](https://github.com/Immortal-CyberGuy/tomato-live-backend/commit/c6f3ea41bfca6776bd39100295d594636cccf516). Orders were scheduled over 110 seconds, leaving ten seconds for delivery in the 120-second window. At the cutoff, all 300 had been created, paid, offered, assigned, picked up and delivered. The harness recorded the report at 120.047 s. It verified 300 final GETs and three terminal streams. The database recorded 100 paired routes and a peak of two slots per rider. All 12 duplicate acceptance probes returned 409. The audit found zero expired acceptances, duplicate wins, capacity violations or unreleased slots.
- **Timing interpretation.** The final run measured 116.85 ms median and 218.08 ms p95 from READY to first offer on the server. The client observed offers after 2.735 s at p95 with two-second polling. Simulated trips last one second. These measurements exercise dispatch and consistency under synthetic traffic. Network conditions, rider behavior and the organizer's load pattern may differ.
- [Live API flow](evidence/live-flow.json) verified the exact signed payment body, private order access, support traces, an actual 30-second handoff, a 60-second offline cutoff, per-customer throttling and a surge outside the normal radius with both orders on one route.

## Feature checklist

This file is the master checklist for the Backend Build brief. Use [ARCHITECTURE.md](ARCHITECTURE.md) for the diagrams, schema, transactions and trade-offs. Check the deployed `/docs` for actual request schemas. Record any new organizer clarification here before changing a contract. Preserve exact route names, hooks and payload keys.

**How to read the checklist** · A checked item records local implementation and verification. Mandatory items only earn credit on the submitted live link. The public checks above record deployment evidence. The release checklist also tracks decisions that only the contestant can make.

| ID | Dashboard rubric | Points | Current evidence |
|---|---|---:|---|
| M1 | API design and auth | 10 | JWTs for four roles, input validation, shared error format and OpenAPI |
| M2 | State machine and idempotency | 15 | Legal state changes, cancellation, duplicate and conflicting keys |
| M3 | Location store | 10 | Indexed latest positions, nearest eligible queries and offline recovery |
| M4 | Dispatch under concurrency | 20 | [300-order public run](evidence/live-final.json) and race tests |
| M5 | Real-time tracking and ETA | 15 | Authenticated SSE, reconnect, position changes, stale and terminal behavior |
| M6 | Payment webhook | 10 | Raw signed bytes, payment gating, replay and amount checks |
| M7 | AI support | 10 | Order-scoped tool calls, verified facts and ops classification |
| ENG | Engineering | 10 | Test suites, simulator, docs and packaging. Public access verified. |
| | **Base rubric** | **100** | Published allocation only |
| B | Any bonus feature working live | **+30** | All three exercised on the public deployment. |

### Required features

- [x] **M1** Verify JWTs, issuer, audience, expiry, role, identity, actor scope and object ownership. Return one error format. Serve OpenAPI at `/docs`.
- [x] **M2** Enforce `PLACED → ACCEPTED → READY → PICKED_UP → DELIVERED` and the documented cancellation policy. Resolve a customer/key pair once and retain the original creation result.
- [x] **M3** Maintain one latest point per rider with a Neon GiST index or local SQLite R*Tree. Use server receipt time. At exactly 60 seconds without a ping the rider becomes ineligible. A fresh ping restores eligibility.
- [x] **M4** Commit READY and a durable dispatch job together. A separate worker handles rider selection, reservation and expiry outside the HTTP request. Select the nearest eligible candidate in range, try the next rider after 30 seconds and retry if supply is absent.
- [x] **M4** Check the deadline after acquiring the write lock. Preserve one accepted assignment per order. Reserve one finite rider slot per offer, convert it on acceptance and release it once on delivery, expiry or cancellation.
- [x] **M5** Stream a customer-owned snapshot, status, movement and changing ETA. Include remaining route stops, a 5 m/s straight-line speed assumption and 60 seconds for handoff before pickup. Hide stale coordinates and close terminal streams.
- [x] **M6** Verify and deduplicate the signed `payment.succeeded` webhook. Reject invalid signatures, stale timestamps, wrong totals and replayed events. Prevent unpaid acceptance.
- [x] **M7** Answer both required questions from actual scoped reads. Classify delays for ops and state uncertainty when evidence is absent.
- [x] **G1** Run integration tests for simultaneous dispatch, late clicks, retry, rollback and capacity races.
- [x] **G2** Supply a simulator for 200 orders and 100 moving riders. Run the separate 300-order, 120-second workload for M4.

### Bonuses and how to reproduce them

**The dashboard lists one +30 row.** It does not specify stacking or allocation between features. G1 and G2 are good-to-have items with no separate published score. A frontend is optional. No additional invented feature is required.

| Bonus | Local implementation and check |
|---|---|
| Two orders on one route | Give one capacity-two rider two ready orders at the same restaurant before pickup. Choose nearby drop-offs. The two order GETs can share `route_id` with different `stop_no`. Delivery releases one slot at a time. The evaluation audit recorded 73 two-order routes. |
| Surge-aware assignment | With a 5 km base radius, place one fresh capacity-two rider about 6 km from pickup. One waiting order stays unassigned. With two unoffered orders and insufficient local slots, that wave can search up to 10 km. Check `surge` in the order JSON. The saturation run marked 100 surge orders. |
| Rate limiting | With one fresh customer send 31 support requests in under 60 seconds. Expect 429 and `Retry-After` after the first 30. Confirm another customer can still ask and the first can retry when the window clears. The HTTP suite tests both isolation and reset. |

The [pairing rules](tomato/dispatch.py) compare both stop sequences. Drops must be within 1 km, add at most 750 m to the second trip and meet the promises. Stop order is advisory. Surge changes search range while preserving price, expiry and capacity.

Per-process sliding windows are **60 seconds**, per subject and route for authenticated calls. Budgets are 90 pings, 300 offer polls, 30 tracking connections, 30 support calls, 60 admin delay reads and 1,200 for each remaining authenticated route. Actor provisioning allows 30 requests per client address. Mock webhook calls share a 3,000-request budget. The process-local counters reset on restart. A second support limit in Neon enforces 30 questions per minute per customer across cloud instances.

## AI usage log

### Runtime support

[The support module](tomato/support.py) trains a local two-class multinomial naive Bayes intent classifier from 40 example utterances at import. It selects the read tools for an order question. Server code binds the caller’s authorized order before any lookup. The model receives no credentials and cannot change order state or select a different account.

| Question | Tool trace | Example grounded behavior |
|---|---|---|
| Where is my order? | `get_order_snapshot` | Report the verified stage, any available fresh rider position and ETA. |
| Why is it late? | `get_order_snapshot` then `get_delay_evidence` for an active order | Check the promise, time in stage, offer history and location freshness. Return a reason only when supported. |

The dashboard requests exact tool names but supplies no identifiers in the pasted brief. These are the implemented names. A deterministic renderer uses the tool outputs to format facts. A failed order read yields no invented status. A delay lookup failure preserves the verified status. A closed order is answered from its terminal record.

The operator view classifies active orders even before the customer asks. The 30-minute delivery promise and 15-minute preparation budget are local policy choices.

| Ops label | Evidence |
|---|---|
| `NOT_LATE` | Promise has not passed and the preparation budget has not been exceeded. |
| `PREPARATION_DELAY` | Paid, ACCEPTED and over the preparation budget. |
| `NO_ELIGIBLE_RIDER` | Overdue READY order with no rider, no pending offer and an unsuccessful last search. |
| `OFFER_TIMEOUT` | Overdue unassigned READY order with recorded expirations. Mention a currently pending follow-up only if one exists. |
| `LOCATION_STALE` | Assigned rider's location has gone stale. Loss of signal alone does not explain the delay. |
| `IN_TRANSIT_DELAY` | Picked up and past the promised time. No traffic or weather cause is inferred. |
| `UNKNOWN` | Insufficient evidence, unavailable cause, or no active delay classification. |

### Development assistance and verification

| Date | Assistance | Checks and decisions |
|---|---|---|
| 22 Dec 2026 | Codex organized the brief and compared the dashboard, rules and organizer examples. | Recorded the earlier deadline, retained the exact hooks and separated published rules from proposed policy choices. |
| 22 Dec 2026 | Codex assisted with API design, database constraints, dispatch, payment verification, the browser client, tests and documentation. | Real HTTP tests cover concurrent writes, signed requests, user isolation, expiry, stream replay and restart. Payment, authorization, deadlines, ETA and capacity stay in deterministic code. |
| 22 Dec 2026 | Codex helped build the local support classifier, select training examples and test paraphrases. | An early version misread “Is my order out for delivery?” as a delay and “What's delaying my food?” as a status question. Filtering common topic and function words and expanding the training set corrected both. [Regression cases](tests/test_support.py) cover them. |
| 22 Dec 2026 | Codex helped profile and revise the HTTP access path under the simulator. | The [first run](evidence/first-attempt.json) reached 289 READY orders and 263 deliveries by 120 seconds. The server switched from opening connections per request to six pooled readers and one API writer, with separate worker connections. The [rerun](evidence/eval.json) reached 300 READY orders and 300 deliveries. Ping p95 fell from 3,437 to 985 ms. |
| 22 Dec 2026 | Codex assisted with the original browser smoke test and evidence review. | The original tracker test followed one order, observed the SSE connection, asked support, checked mobile layout and reached delivery. The simulator separately audited committed occupancy history. |
| 22 Dec 2026 | Codex implemented Neon transactions, Vercel Queues and the public tests. | The first remote run fell behind. Preserved the failed and successful reports, checked hosting latency, changed client scheduling and verified slot history directly on Neon. Later changes reduced lock contention for targeted jobs. The public workload was repeated after deployment with 110 seconds of arrivals and a 120-second cutoff. |
| 22 Dec 2026 | Codex helped redesign the simulator around a single pizza delivery, create the map and icons, integrate the credited photo and font, and write guided and automatic browser checks. | The interface explains the roles and compares the two riders. Payment verification, dispatch decisions and estimated arrival remain on the server. [Browser checks](#browser-checks) passed locally in both modes, with 24 live events in each run. All 36 backend tests passed again. |

## Submission

**Round 2 deadline** · Saturday **26 December 2026, 11:59 PM IST** under the [contest rules](https://acciojob.com/aiopen/rules). The personalized dashboard lists 27 December. Use the earlier deadline. Links lock on submission. Complete the walkthrough as soon as the portal allows after submission.

### Release checklist

- [x] Produce a fresh [public repository](https://github.com/Immortal-CyberGuy/tomato-live-backend) after the 21 December brief unlock, with `README.md`, [ARCHITECTURE.md](ARCHITECTURE.md), [.env.example](.env.example), role setup, feature status and AI usage notes.
- [x] Check tracked files and Git history for private environment files, key material, tokens and logs. Only the organizer's public synthetic payment fixture is included.
- [ ] Preserve genuine incremental commits across the five development days requested by the dashboard. The first development session covered 22 December IST. Make changes on the dates you actually work and review the public history again before submitting.
- [x] Clone the public repository into an empty directory, install dependencies, initialize the local demo and run the full suite. All 36 tests passed in 68.163 seconds on `c6f3ea4` with real deadlines enabled. Repeat after any implementation change.
- [x] Deploy to a persistent public HTTPS address. Verify database durability across restarts and ensure background dispatch and expiry run without an open browser. Keep test actor creation enabled, configure the evaluator’s designated mock fixture and protect the independent JWT key.
- [x] Check the public origin in incognito, including `/`, `/docs`, `/health`, actor creation, signed payment, nearest selection, timeout and reassignment, tracking, both support questions and the three bonuses. Confirm a fresh user needs no hosting login.
- [x] Repeat the 100-rider workload on the public host and retain sanitized evidence. Verify both timely work and the absence of duplicate assignments or rider overload. Report partial results accurately.
- [x] Prepare the GitHub URL, working live URL and a three-line draft totaling at most 600 characters. The interview begins from those lines. Check both links before submitting.
- [ ] Submit only after the contestant can confirm solo authorship, understanding of every line, accurate AI attribution and compliance with the build window. No teams, copied solutions, shared solution code, proxy walkthrough or duplicate accounts.
- [ ] Complete the one-attempt camera-and-microphone walkthrough personally. Keep the application available without intervention through **31 January 2027**. Monitor health, backlog, storage, certificates and any hosting limits.

### Three-line submission draft

The submission links are [GitHub](https://github.com/Immortal-CyberGuy/tomato-live-backend) and [the public app](https://tomato-live-backend-lilac.vercel.app). The contestant should review the draft below and the published AI log before making the personal declaration.

```text
Tomato Live assigns paid, ready orders to nearby riders and gives customers live tracking, an ETA and evidence-based answers.
FastAPI, a durable dispatch queue and transactional rider slots prevent double assignment. SSE carries updates, and a local model selects order tools.
Next I would calibrate ETA against real trip times and measure performance under sustained citywide traffic.
```

### Walkthrough

The dashboard gives **50% to the project and 50% to the walkthrough**. Prepare for **15–20 minutes, one attempt** with camera and microphone on. Ranking is within level. The four published dimensions are problem understanding, build quality, AI judgment and explanation.

| Question from the dashboard | Demonstrate with the implementation |
|---|---|
| How do you prevent double assignment? | Separate two hazards. A unique order assignment prevents two winners for one order. A fixed number of physical slots prevents different orders exceeding a rider's capacity. Show reservation, conversion, release and the race tests. |
| What happens if a rider accepts after timeout? | Compare server time to the persisted 30-second deadline after acquiring the writer lock. A late request loses even if cleanup is delayed. Show how expiry releases only that reservation and queues the next candidate. |
| How do location writes scale? | Explain the 20 pings/s average for 100 riders and synchronized bursts. Show current-row updates, spatial filtering, exact distance and the 60-second eligibility cutoff. Discuss writer contention, measured p95, persistent storage and scale limits. |

Trace a real order from creation through delivery. Show the failed run, the pool change and the repeated workload. Explain why the language classifier selects read-only tools and why authorization, settlement and dispatch stay outside the model. Describe where the implementation still needs improvement.

### Research and scope

The personalized **Tomato Live** brief and the subsequently supplied rules define this project. Round 1 tested fundamentals. Shortlisting and the new brief unlocked on 21 December. The [event page](https://acciojob.com/aiopen) gives a microVM as a **sample** Backend problem. Its timing target and Scale-level dashboard belong to that example. The [organizer’s event listing](https://api.unstop.com/hackathons/india-ai-open-2026-free-ai-talent-contest-for-students-and-engineers-acciojob-1820502) describes the solo competition and gives precedence to the rules in a conflict.

The [organizer explainer](https://www.youtube.com/watch?v=ZmsEwJyAoIs) emphasizes defending choices and explaining a fix. The earlier public material reviewed on 22 December did not establish a previous Tomato winner strategy, hidden bonus formula or exact hidden tests. Referral rewards and the overall ₹1.2 lakh cash pool for the top 20 are separate from the feature rubric.

Final results are scheduled for 11 January 2027 and company interviews from 12 January for roles the candidate applies to. The [rules](https://acciojob.com/aiopen/rules) mention a 48-hour recheck window after results. Preserve the report and reproducible evidence.

# Tomato Live

**Food delivery dispatch and tracking** · India AI Open 2026 · Software Engineer (Backend) · Build

[Try a delivery](https://tomato-live-backend-lilac.vercel.app/) · [API docs](https://tomato-live-backend-lilac.vercel.app/docs) · [OpenAPI JSON](https://tomato-live-backend-lilac.vercel.app/openapi.json) · [Health](https://tomato-live-backend-lilac.vercel.app/health) · [Architecture](ARCHITECTURE.md)

When the kitchen marks a paid order ready, a worker offers it to the nearest online rider with room. Each offer reserves one slot for 30 seconds. Customers can follow the rider, see the arrival estimate change and ask what is causing a delay.

**Verification** · [39 automated tests](tests/) passed with real deadlines enabled. The [public load run](evidence/live-final.json) delivered 300 simulated orders with 100 riders in two minutes, with zero double assignments and zero capacity violations.

**Try it in the browser.** Select **Place demo order**, then **Pizza is ready**. Compare the two riders, send Ravi to the restaurant and start the delivery. Open **Ask about this order** or **Activity** during the trip. **Play full demo** runs all five stages automatically. The browser uses the public API with simulated people, locations and payments. No purchase is made.

## Feature status

| Requirement | Status and verification |
|---|---|
| M1 · Roles and validation | Implemented. Four JWT roles, ownership checks, validated requests, consistent errors and [OpenAPI](https://tomato-live-backend-lilac.vercel.app/docs). |
| M2 · Orders | Implemented. Legal transitions, cancellations and customer-scoped idempotency. [Order logic](tomato/orders.py) |
| M3 · Locations | Implemented. Five-second pings, indexed proximity search and a 60-second offline threshold. [Neon schema](tomato/neon.sql) · [Local schema](tomato/schema.sql) |
| M4 · Dispatch | Implemented. A separate [worker](worker.py) processes durable jobs. Each order has one winner and each rider has a fixed number of slots. [Dispatch code](tomato/dispatch.py) |
| M5 · Tracking | Implemented. Customer-only server-sent events (SSE), replay, changing ETA and terminal closure. [HTTP handlers](tomato/api.py) |
| M6 · Payments | Implemented. Verify the exact signed body, timestamp and amount. Reject reused events and block unpaid acceptance. [Verifier](tomato/auth.py) |
| M7 · AI support | Implemented. [Order-scoped tools](tomato/support.py) and evidence-based delay labels for operators. |
| G1 and G2 | [Race tests](tests/test_dispatch.py) and a [simulator](scripts/simulate.py) for 100 moving riders with 200 or 300 orders. |
| Bonuses | Implemented and [exercised live](evidence/live-flow.json). Two-stop routes, surge-aware search and rate limiting. |

## Local setup

Use Python 3.12 with SQLite R*Tree support. Run the following commands in a terminal.

```sh
git clone https://github.com/Immortal-CyberGuy/tomato-live-backend.git
cd tomato-live-backend
python -m venv .venv
```

Activate the environment in each terminal with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash.

```sh
python -m pip install -r requirements.txt
python init_demo.py
python -m tomato
```

Open [localhost](http://127.0.0.1:8000/) or [local API docs](http://127.0.0.1:8000/docs). Run the initializer only once. It creates a local `.env` from [.env.example](.env.example) with a random JWT key, the public mock payment fixture and actor creation enabled. It refuses to overwrite an existing file. Restart with `python -m tomato`. Alternatively, run `docker compose up --build` after initialization. Compose persists SQLite in a named volume.

| Setting | Purpose |
|---|---|
| `JWT_SECRET` | Private signing key of at least 32 characters, independent of the payment fixture. |
| `PAYMENT_WEBHOOK_SECRET` | Use the organizer’s public fixture `whsec_aiopen_r2_test` for synthetic payments only. |
| `ENABLE_EVAL_ACTORS` | Set to `true` for the demo and evaluator. Disabled in the template. |
| `TOMATO_DB`, `WORKERS`, `PORT` | Local defaults are `data/tomato.db`, two dispatch threads and port 8000. |
| `DISPATCH_RADIUS_M`, `SURGE_ENABLED`, `BATCH_ENABLED` | Default radius 5,000 m. Both optional dispatch features are enabled. |
| `TOMATO_CLOUD`, `DATABASE_URL` | Production runs with cloud mode enabled and the connection supplied by Vercel’s Neon integration. See [deployment](ARCHITECTURE.md#deployment). |

## Test logins

Call `POST /api/eval/actors` once without a token. This creates one isolated fleet. Use the returned JWTs for the next 24 hours. Do not combine actors from different calls.

```json
{"riders":2,"restaurants":1,"customers":2,"near":{"lat":12.9716,"lng":77.5946},"rider_capacity":2}
```

The response contains `riders` with `id`, `token` and `capacity`, plus `restaurants` and `customers` with `id` and `token`. Paste the relevant token into **Authorize** in Swagger UI or send `Authorization: Bearer <token>`.

| Role | Credential | Access |
|---|---|---|
| Customer | `customers[0].token` | Place, read, track and ask about own orders. Use the second customer to verify isolation. |
| Restaurant | `restaurants[0].token` | Accept a paid order and mark it ready. |
| Rider | `riders[i].token` | Share a location, inspect and accept own offers, pick up and deliver. |
| Admin | Run `python -m tomato admin-token` in a trusted terminal with the same local configuration as the server. | Inspect orders, check `GET /api/admin/delays` and cancel before pickup. Admin credentials are never issued by the public hook. |

## API walkthrough

Use the [public origin](https://tomato-live-backend-lilac.vercel.app/) or `http://127.0.0.1:8000`. Send JSON. Replace path parameters with the IDs returned by the service.

1. Each rider sends `POST /api/riders/:id/location` every five seconds. Try `{"lat":12.9717,"lng":77.5947}` for the first rider and a point farther away for the second.
2. As the customer, send `POST /api/orders` with `Idempotency-Key: demo-001` and the body below. The response includes `id`, `status` and `total` in paise. Repeating the same input and key returns the original response. Changing the input under that key returns 409.

```json
{"restaurant_id":"<restaurant-id>","items":[{"sku":"meal","quantity":1}],"dropoff":{"lat":12.974,"lng":77.599}}
```

3. Pay locally with `python scripts/pay.py <order-id> 12900` for one meal. The [helper](scripts/pay.py) sends `POST /api/payments/webhook` with the following shape. Sign the exact transmitted bytes using the configured fixture. The timestamp must be within 300 seconds of server time.

```json
{"id":"evt_1","type":"payment.succeeded","data":{"order_id":"<order-id>","amount":12900}}
```

```text
X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>
```

4. The restaurant sends `POST /api/orders/:id/status` with `{"status":"ACCEPTED"}`, then `{"status":"READY"}`. This commits a dispatch job. The worker selects the rider.
5. Each rider checks `GET /api/riders/:id/offers`. A pending response looks like `{"offers":[{"offer_id":"…","order_id":"…"}]}`. The recipient calls `POST /api/riders/:id/offers/:offerId/accept` before the 30-second deadline. The assigned rider then sends `PICKED_UP` and `DELIVERED` through the status endpoint.
6. Inspect `GET /api/orders/:id` or open `GET /api/orders/:id/track` as the customer. Send `Last-Event-ID` to resume. For support, call `POST /api/support/ask` with `{"order_id":"<order-id>","question":"Why is it late?"}`.

```sh
curl -N -H "Authorization: Bearer <customer-token>" "http://127.0.0.1:8000/api/orders/<order-id>/track"
```

A customer can cancel while `PLACED`. The restaurant or admin can cancel before pickup. Send `{"status":"CANCELLED"}`. API errors contain `error.code`, `error.message` and `error.request_id`.

## Tests and evidence

Run the full suite in the activated environment. Tests use temporary local databases. The long test waits for the real offer, offline and rate-limit deadlines.

```powershell
$env:TOMATO_LONG_TESTS = "1"
python -m unittest discover -s tests -v
```

In Bash use `TOMATO_LONG_TESTS=1 python -m unittest discover -s tests -v`. Without this flag the real-time test is skipped.

With the local server running, use a second terminal to run each profile separately. The optional `--db` audit must point to the running service’s SQLite database. All mutations go through HTTP.

```sh
python scripts/simulate.py --profile g2 --db data/tomato.db
python scripts/simulate.py --profile eval --db data/tomato.db
python scripts/simulate.py --profile saturation --db data/tomato.db
```

| Recorded check | Result |
|---|---|
| [300 orders on Vercel](evidence/live-final.json) | 100 moving riders, 300 delivered by 120 seconds, zero duplicate wins, expired accepts, capacity violations or unreleased slots. Server-side READY to first offer was 218 ms at p95. |
| [200-order simulator](evidence/live-g2.json) | All 200 deliveries verified with 100 riders in 53.984 seconds, including 13.984 seconds after the arrival window. |
| [Local saturation](evidence/saturation.json) | 200 slots held while 100 orders waited. All 300 completed after release. |
| [Live API flow](evidence/live-flow.json) | Four roles, forged and replayed payments, timeout handoff, five competing accepts, order support, offline recovery, batching, surge and rate limiting. |

The 300-order run scheduled arrivals over 110 seconds inside a 120-second window. It used HTTP/2, 80 connections, staggered five-second pings, two-second offer polling, one-second simulated trips and three sampled streams. The Neon audit replayed committed slot history. These measurements describe the included workload. They do not establish sustained citywide throughput.

<details>
<summary>Repeat the public checks</summary>

Use only a deployment you operate. Set `PAYMENT_WEBHOOK_SECRET` in the current shell to the public fixture above. The [live checks](scripts/verify_live.py) default to this project's deployment and skip the optional private operator check. The database audit requires a linked project and the local Vercel CLI. Omit the CLI wrapper and `--neon-audit` for HTTP-only simulation.

```sh
python scripts/verify_live.py
vercel env run --environment production -- python scripts/simulate.py --base-url https://tomato-live-backend-lilac.vercel.app --profile eval --connections 80 --http2 --stagger --poll 2 --arrival-window 110 --neon-audit
```

With Chrome and Node 20.12, run `node --experimental-websocket scripts/check-browser.mjs` against the local app. Append `--auto` for pause and resume testing. Pass the public URL before the flag to check the hosted demo. Screenshots and new test reports stay in the ignored `reports/` directory.

</details>

## AI usage log

**Runtime.** A [local naïve Bayes model](tomato/support.py) recognizes two intents. “Where is my order?” calls `get_order_snapshot`. “Why is it late?” also calls `get_delay_evidence` for active orders. The API verifies ownership before either tool runs. The model cannot select another order or change payment or dispatch state. Missing evidence yields an unknown reason. No external model key is required.

| Date (IST) | AI assistance | Verification and decisions |
|---|---|---|
| 22 Dec 2026 | Codex generated implementation code for the API, storage, queue, support model, browser demo, tests and documentation, and assisted with deployment. | Role, replay, race, restart and timeout tests exercise the deterministic rules. Paraphrase tests caught two intent errors. The training examples and word filters were revised. |
| 22 Dec 2026 | Codex helped diagnose slow runs and adjust pooling, scheduling and lock scope. | The [first local run](https://github.com/Immortal-CyberGuy/tomato-live-backend/blob/79773d3/evidence/first-attempt.json) missed the target. An [early public run](https://github.com/Immortal-CyberGuy/tomato-live-backend/blob/79773d3/evidence/live-first-attempt.json) stopped at 137 ready orders. Later runs changed client scheduling as well as server code. The final report records both settings and outcomes. |
| 24 Dec 2026 | Codex reviewed the evaluator contract, isolated HTTP tests from cloud settings, separated active queue delay from dormant demo jobs and condensed the documentation. | Contract tests check methods, header names, actor fields and the offer inbox. Queue tests cover a returning rider and overdue expiry. |

The demo uses an original illustrated map, [pizza photography from Unsplash](https://images.unsplash.com/photo-1574071318508-1cdbab80d002) and [DM Sans under the SIL Open Font License](tomato/ui/OFL.txt).

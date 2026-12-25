# Tomato Live | Backend implementation guide and scorecard

**India AI Open 2026 · AccioJob · Round 2 · Software Engineer (Backend) · Build**

**Owner** Abhishek · **Brief reviewed** 22 December 2026 · **Status** Planning only. No service, test result, live link or bonus is claimed here.

> **Build one reliable order journey.** A customer places an order once, even after a retry. The restaurant can accept it only after verified payment. When the food is ready, a background worker offers it to the nearest eligible rider. Only one rider can win, even under races. The customer sees movement, status and an updated ETA, and can ask why the order is late. The answer must come from that same order's records.

> **Plan to submit on Saturday 26 December 2026 well before 11:59 PM IST.** Abhishek’s dashboard gives Sunday 27 December, 11:59 PM IST. The [event timeline](https://acciojob.com/aiopen) also shows the 27th. The [published rules](https://acciojob.com/aiopen/rules) say the 26th and exclude late submissions. The [organizer’s Unstop listing](https://api.unstop.com/hackathons/india-ai-open-2026-free-ai-talent-contest-for-students-and-engineers-acciojob-1820502) defers to the rules on conflicts. Preserve the earlier target until an explicit clarification. Allow time for the walkthrough.

**Start here** · [Priorities](#priorities) · [Scorecard](#scorecard) · [API contract](#api-contract) · [Open decisions](#open-decisions) · [Design](#design) · [Implementation](#implementation) · [Verification](#verification) · [Extras](#extras) · [Build schedule](#build-schedule) · [Submission](#submission) · [Walkthrough](#walkthrough) · [Research](#research)

## Priorities

Tomato operates in one city at **50,000 orders a day**. The central problem is coordinating several independent actions that can happen at the same time, arrive twice or arrive late. A pretty demo can hide those problems. An API tester will send requests directly to the deployed service.

1. **Deliver the full API journey on the live host first.** Cover M1–M7, the three test hooks, JWT roles, OpenAPI and live tracking. Frontend is optional. The real-time requirement still applies without a map.
2. **Prove it survives races.** Build automated tests alongside dispatch. Run the 200-order simulator and the separate 300-order rehearsal. Check how many orders got served as well as whether anything was double-assigned.
3. **Attempt one named bonus when the core passes.** Start with rate limiting. Measure its effect on normal traffic. Pursue batching or surge handling only if they preserve every mandatory guarantee.
4. **Prepare to explain each decision while writing code.** The dashboard splits the result evenly between project and walkthrough. Keep the test, the bug it exposed, the fix and the trade-off. Budget rehearsal time.
5. **Skip unrelated scope.** No pitch deck, mobile app, real payment provider, real restaurant integrations, map vendor, custom model training, fleet of microservices or extra product feature is required. A working `/docs` plus reproducible API examples serve the evaluator directly.

### How to use this file in every coding session

- Read this file before changing code. Use the **dashboard** entries as the Tomato contract, **rules** for contest conduct, and **proposals** as editable engineering decisions. A newer explicit organizer clarification can change a requirement. Record the date, source and changed behavior here first.
- Treat the checklist as a work ledger. Leave an item open until its stated proof exists. Track progress as **planned → implemented → locally verified → live verified**. A local test alone cannot close a mandatory live requirement. Preserve negative results and skip reasons.
- For each change, identify the requirement ID, update the matching API schema, tests, docs and evidence together, and note any remaining uncertainty. Never promote a guessed payload, timeout or tool name to an organizer rule.
- Keep this file the single project checklist. The eventual `ARCHITECTURE.md` expands the design. The running OpenAPI document describes the implementation. Reconcile disagreements before shipping. Keep private deployment credentials and unredacted logs out of all three.

## Scorecard

**Dashboard** · Requirements are marked individually. Mandatory items earn credit only when they work on the submitted live link. The project rubric below totals **100 base points**. Project and walkthrough each carry **50%** of Round 2. The portal gives no reliable formula for converting bonus points into the final score.

| ID | Project area | Points | Proof to keep | State |
|---|---|---:|---|---|
| M1 | API design, roles, validation, errors, docs | 10 | Four JWT roles, a denied request, consistent errors, working `/docs` | Planned |
| M2 | Order lifecycle and creation retries | 15 | Legal path, illegal transitions, cancellation and concurrent duplicate creates | Planned |
| M3 | Location storage | 10 | Efficient pings, nearest lookup, 60-second cutoff and recovery | Planned |
| M4 | Dispatch under concurrency | 20 | 100 riders, 300 orders in 120 seconds, zero double assignments, no capacity breaches | Planned |
| M5 | Real-time tracking and ETA | 15 | Customer stream showing status, movement and changed ETA | Planned |
| M6 | Signed payment webhook | 10 | Valid event applied once, forgery and replay rejected, unpaid acceptance blocked | Planned |
| M7 | AI support | 10 | Both questions answered using actual tool calls, factual responses and operations labels | Planned |
| ENG | Engineering quality | 10 | Tests, reliable deployment, reproducible setup and documentation | Planned |
| | **Base** | **100** | | |
| B | Any listed bonus working live | **+30** | Reproducible live behavior with normal traffic still passing | Optional |

**Where time pays off.** M2, M4 and M5 account for 50 of the 100 base points. Their tests depend on working actors, auth, payment and location ingestion. Build those dependencies early. A single story that covers payment, READY, assignment and a moving ETA demonstrates much more than isolated endpoints.

**Scope beyond the base rubric.** G1 race integration tests and G2 the 200-order simulator are *good to have*. They make strong engineering evidence. The brief assigns neither a separate point value. Batching, surge-aware assignment and rate limiting share **one** bonus row. No published evidence here guarantees +30 per feature, +10 each, +90 total, a maximum final score of 130, or a reward for an unrelated feature. See [Extras](#extras).

### Work ledger

| Stage | What closes it | Evidence to fill in |
|---|---|---|
| Contract | Every route, hook, header and payload below documented and exercised | OpenAPI URL and smoke test |
| One full order | Fresh actors through payment, dispatch, delivery, tracking and support | Sanitized request and stream transcript |
| Parallel orders | G1 plus both simulator modes, with real successful assignments | Test run, seed, counts, latency and violations |
| Optional work | Each claimed bonus demonstrable independently | Live steps and expected response |
| Handoff | New clone works, public link works, both required Markdown files accurate | Commit, deployment and verification date |
| Interview | Explain the three named questions, one bug and AI decisions from actual work | Rehearsal notes |

## API contract

**Dashboard** · Preserve the HTTP methods, paths, field casing, header names and top-level response shapes. `:id` is a path parameter. In OpenAPI, write it as `{id}` and `:offerId` as `{offerId}`. The access rules below implement the stated roles and ownership. The exact permission matrix is a proposal where the brief leaves it open.

| Method and path | Caller | Required behavior |
|---|---|---|
| `POST /api/orders` | Customer | Require `Idempotency-Key`. Create one order. Return order JSON with `id`, `status`, `total`. |
| `POST /api/orders/:id/status` | Authorized actor for the transition | Validate the current state, requested state, ownership and payment. Entering READY enqueues work. |
| `POST /api/riders/:id/location` | That rider | Accept coordinate pings every 5 seconds. Update the rider's last known position and freshness. |
| `POST /api/riders/:id/offers/:offerId/accept` | That rider, for their own offer | Atomically claim the still-valid offer, respecting assignment and capacity. |
| `GET /api/orders/:id` | Customer who owns it, permitted participants | Return the persisted order, including top-level `id`, `status` and `total`. |
| `GET /api/orders/:id/track` | Customer who owns it | Selected option is SSE. The brief alternatively allows a documented WebSocket channel. One working transport suffices. |
| `POST /api/eval/actors` | Evaluator, via deployment flag | Create test riders, restaurants and customers near the requested coordinates. Return tokens in the shape below. |
| `GET /api/riders/:id/offers` | That rider | Return that rider's open offers. Use `{"offers":[]}` when empty. |
| `POST /api/payments/webhook` | Mock payment provider | Check `X-Signature` against the raw request. Reject forgeries and replays. |
| `POST /api/support/ask` | Authorized customer | Answer “where is my order?” and “why is it late?” through tools. Classify delays for operations. |
| `GET /docs` | Evaluator | Serve usable OpenAPI documentation on the same public host. |

### Hook 1 · Create actors

The dashboard uses shorthand such as `n`. Use the requested counts and generate fresh, functional IDs and JWTs. The strings below are placeholders.

**Example request**

```json
{
  "riders": 2,
  "restaurants": 1,
  "customers": 1,
  "near": {"lat": 12.9716, "lng": 77.5946},
  "rider_capacity": 2
}
```

**Expected response shape**

```json
{
  "riders": [
    {"id": "r1", "token": "<rider-1-jwt>", "capacity": 2},
    {"id": "r2", "token": "<rider-2-jwt>", "capacity": 2}
  ],
  "restaurants": [{"id": "s1", "token": "<restaurant-jwt>"}],
  "customers": [{"id": "c1", "token": "<customer-jwt>"}]
}
```

- [ ] Enable the hook with an environment flag on the actual evaluation deployment. Proposed name `ENABLE_EVAL_ACTORS=true`. Default it off outside the isolated contest environment. The dashboard specifies the flag behavior only.
- [ ] Accept counts sufficient for the simulations. Honor `rider_capacity` per rider. Seed usable pickup and delivery positions close to `near`. Never require manual database edits, a personal login or a second unpublished key to run the documented test flow.
- [ ] Issue tokens accepted by the protected APIs immediately. Do not issue an admin from this endpoint. Provide a separate safe way to exercise the admin role.
- [ ] Repeated runs create independent actors. Keep fixture data synthetic. Ensure older seeded riders cannot silently intercept later test offers. Use fresh locations and explicit run isolation for synthetic actors if needed. Document when riders become eligible.

### Hook 2 · List offers

```json
{"offers":[{"offer_id":"of1","order_id":"o1"}]}
```

- [ ] Return pending, unexpired offers to the correct rider. Filter by the server’s current time even if a cleanup job is late. Hide accepted, expired and cancelled offers.
- [ ] Feed `offer_id` into the `:offerId` path segment. A different rider must fail even if they know both IDs. The API must work by polling without a rider app.

### Hook 3 · Sign and receive a payment

```json
{"id":"evt_1","type":"payment.succeeded","data":{"order_id":"o1","amount":12900}}
```

```text
X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>
```

- Use the created order's actual `id` and `total` in place of the example. Timestamp unit is seconds. The input to the standard HMAC library is the timestamp text, one ASCII period and the **exact bytes transmitted**. Signing compact JSON then sending reformatted JSON must fail.
- **Dashboard test fixture** · The evaluator expects the deployment's mock webhook secret to be `whsec_aiopen_r2_test`. Set it through the hosting environment, e.g. `PAYMENT_WEBHOOK_SECRET`. This known test value cannot secure real money. Keep this mock endpoint separate from any real provider. Never reuse the fixture for JWTs or real credentials. Keep actual secrets out of examples, logs and Git history.
- The dashboard specifies neither a real provider nor a payment UI. A local helper that signs and posts the exact saved bytes makes this path reproducible. Do not expose a public endpoint that signs arbitrary requests.

## Open decisions

The following are **working defaults** for decisions the brief leaves open. If the signed-in problem page supplies sample requests, another specification or an organizer clarification, reconcile these entries before freezing the API. A collapsed FAQ title alone supplies no answer.

| Question left open | Default for a first build | Check before locking the contract |
|---|---|---|
| Which deadline and when must the walkthrough finish? | Submit and be ready to complete it on 26 Dec. Follow the displayed launch window after submission. | Dashboard vs rules conflict. No separate confirmed interview cutoff in the paste. |
| Which exact AI tool names? | Isolate names in one registry. Examples are `get_order_snapshot` and `get_delay_evidence`. | The checklist demands exact names but the pasted M7 gives none. Check the expanded brief and any official attachment. Never call these examples official. |
| What creates a valid order? | Customer from JWT, restaurant by ID, validated item quantities and prices from a demo menu or a clearly documented mock input, customer drop-off from seeded data or coordinates. | Exact body, item identifiers, pricing and units are absent. A newly seeded customer must be able to place an order using documented inputs. |
| What do payment and acceptance each do? | Webhook sets paid. Restaurant separately transitions PLACED to ACCEPTED. | Payment is a necessary condition. Auto-accept is unspecified. Change only with evidence. |
| Which statuses and cancellations are allowed? | Use the matrix below. Keep assignment separate from order status. | Confirm cancellation spelling, cutoffs and authority. |
| Which rider qualifies? | First valid location ping establishes freshness. Use 5,000 m from restaurant as a configurable example, inclusive. Break distance ties by rider ID. | No official radius, initial online state or tie-break is given. |
| How fresh must a webhook be? | Enforce a configurable ±300 s window plus durable duplicate detection. | Timestamp tolerance and rejection codes are design choices. |
| What does each error or event look like? | Stable JSON errors and typed SSE messages below. | Check for a separate schema. Do not add wrappers to the specified hooks or order JSON. |
| What counts as late? | Compare against a documented promise or stage budget and expose the evidence. | No SLA, ETA formula or official label taxonomy supplied. |
| How are bonus points allocated? | Prove one named bonus first. | No stacking, partial-credit or weighting formula is stated. |

### Proposed examples for the unspecified bodies

These examples make the plan testable. Replace them in the final README with verified requests against the deployed service. Keep the exact hook contracts above unchanged.

| Action | Proposed input | Expected result |
|---|---|---|
| Create | `{"restaurant_id":"s1","items":[{"sku":"meal","quantity":1}],"dropoff":{"lat":12.974,"lng":77.599}}` with a customer token and `Idempotency-Key: demo-001` | Every test restaurant would need the documented `meal` fixture. Example `{"id":"o1","status":"PLACED","total":12900}` in integer minor units. |
| Change status | `{"status":"ACCEPTED"}` then `{"status":"READY"}` in separate authorized calls | Updated order. An unpaid transition leaves it PLACED. |
| Ping | `{"lat":12.9717,"lng":77.5947}` | Latest point stored, freshness based on server receipt time. |
| Accept offer | Rider token and path IDs. Allow empty body. | A single assignment exists. Order stays READY until pickup. |
| Ask | `{"order_id":"o1","question":"why is it late?"}` | Factual answer, supporting status and ETA when known, and a reason label useful to ops. |
| Reject an illegal action | `{"status":"DELIVERED"}` on a PLACED order | Example `{"error":{"code":"INVALID_TRANSITION","message":"Order must be picked up first.","request_id":"req_1"}}` |

## Design

**Required architecture** · An order API, a queue-driven asynchronous dispatch worker, rider location ingestion and a real-time gateway. Dispatch must never run inside the HTTP request. One deployment with clear module boundaries is allowed. Any stack and any AI development tool are permitted.

**Proposed starting point** · Use the stack Abhishek can best explain. A practical example is TypeScript with a small HTTP framework, PostgreSQL with PostGIS, a durable jobs table, a background worker loop, SSE and a tool-calling model. Start with one always-on deployment and one database. No framework, database brand, model or hosting vendor is mandated.

```mermaid
flowchart LR
    C[Customer] -->|create, read, ask| API[HTTP API and JWT checks]
    S[Restaurant] -->|accept and mark ready| API
    R[Rider] -->|pings, offers, accept, pickup, deliver| API
    P[Mock provider] -->|signed raw event| H[Payment verification]
    API --> DB[(PostgreSQL and PostGIS)]
    H --> DB
    DB -->|committed jobs| W[Dispatch and expiry worker]
    W -->|offers, reservations, retries| DB
    DB -->|committed changes| G[SSE gateway]
    G -->|status, position, ETA| C
    API --> A[Support assistant]
    A --> T[Authorized read-only tools]
    T --> DB
```

### What happens to one order

1. **Create.** Customer C1 submits an order with key K. A network retry sends K again. Both responses identify O1. C2 cannot read O1.
2. **Pay.** Restaurant S1 attempts ACCEPTED too early and is denied. A correctly signed success for O1’s exact total is recorded once. A duplicate event cannot charge or accept it again.
3. **Prepare.** S1 accepts, then marks READY. The database commits the state change and a queue entry together. The request can return before a rider is found.
4. **Offer.** The worker chooses nearby R1. The order remains READY while the offer is pending. If R1 fails to respond within 30 seconds, R2 gets the next offer. R1’s late click cannot displace R2.
5. **Carry.** R2 accepts. Their one reserved slot becomes one occupied slot. Only R2 can pick up O1. New coordinates update C1’s stream and ETA. Support sees the same snapshot.
6. **Finish.** R2 delivers. One slot is released, the final status reaches C1, and later unrelated R2 movement is no longer visible to C1.

### Data model to document in ARCHITECTURE.md

The following is a proposed schema. Each row explains what must remain true if storage choices change.

| Records | Important fields or keys | Guarantee |
|---|---|---|
| Actors, restaurant profiles, rider profiles | ID, role, pickup or demo drop-off, rider capacity | Identify owners server-side. Capacity is a positive integer. |
| Orders and items | ID, customer, restaurant, drop-off, total, status, paid time, promised time, version | One source for status and total. Freeze amount once placed. |
| Idempotency records | Unique customer + key, canonical request fingerprint, order ID, creation response | Retrying a request cannot create a second order. |
| Payment events | Unique provider event ID, order ID, amount, received time, outcome | One successful settlement per order, including when provider IDs differ. |
| Current rider locations | Rider primary key, geography point, server-seen time, optional sequence | One current row per rider. Spatial index for radius searches. |
| Rider slots | Rider + slot number, state, order ID, offer ID | Create exactly capacity slots. One holder per slot, one occupied or reserved slot per order. |
| Offers | ID, order, rider, attempt, status, issued time, expiry | At most one pending offer per order. Retain expired attempts for retry policy. |
| Assignments | Unique order ID, rider, slot, accepted time, completion time | One accepted rider per order. Preserve history after releasing a slot. |
| Jobs | Job type, order or offer ID, generation, due time, lease, attempts | Unique logical work item. Recover after crashes. Index runnable jobs. |
| Order history and event outbox | Order ID, per-order sequence, event type, time, payload | Audit transitions, publish after commit and recover from lost notifications. |
| Support decisions | Order, reason, observed facts, tool names, time | Explain a classification without storing secrets or unnecessary conversation content. |

**Trade-offs to defend.** A database queue makes the READY write and its job atomic. It needs polling, lease recovery and cleanup. PostGIS avoids reconciling a second location store for the first build. Repeated spatial writes still need measurement. SSE fits a one-way customer feed while riders already send HTTP pings. Long-lived connections require a host and proxy that actually stream. A single service is simpler to deploy, but blocking work or a restart can affect several modules at once.

### Technical references for the proposed design

Use these for implementation mechanics. They do not add score criteria.

- [PostgreSQL row locks](https://www.postgresql.org/docs/current/explicit-locking.html), [queue consumers and SKIP LOCKED](https://www.postgresql.org/docs/current/sql-select.html), [partial unique indexes](https://www.postgresql.org/docs/current/indexes-partial.html) and [wall time versus transaction time](https://www.postgresql.org/docs/current/functions-datetime.html).
- [PostGIS radius filtering](https://postgis.net/docs/ST_DWithin.html) and [distance ordering](https://postgis.net/docs/ST_Distance.html). Geography measurements are in metres.
- [OpenAPI specification](https://spec.openapis.org/oas/latest.html), [SSE event framing and reconnection](https://html.spec.whatwg.org/multipage/server-sent-events.html) and [HTTP 429](https://www.rfc-editor.org/rfc/rfc6585#section-4).
- [JWT best practices](https://www.rfc-editor.org/rfc/rfc8725), [OWASP object authorization](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/), [raw webhook bodies](https://docs.stripe.com/webhooks) and [standard HMAC and comparison APIs](https://nodejs.org/api/crypto.html). Use Tomato’s own header and signature contract.

## Implementation

The bold requirement at the start of each section comes from the dashboard. The checkboxes include proposed safeguards and tests. They are implementation guidance unless specifically required above.

### M1 · Access and validation

**JWT for customer, restaurant, rider and admin. Validate inputs and return one consistent error format.**

- [ ] Verify JWT signature, approved algorithm, expiry, issuer and audience using a maintained library. Derive actor ID and role from the verified identity. Ignore attempts to assign oneself a role through the body.
- [ ] Authorize each resource separately. Knowing an order ID is insufficient. Apply the same checks to streams and support tools as to order reads. Limit riders to their own pings and offers. Limit restaurants to their own orders.
- [ ] Provide an actual admin capability such as a read-only delay summary. Document a safe test login procedure for all roles. Keep an admin from bypassing payment or lifecycle constraints.
- [ ] Validate required headers, IDs, enum values, body sizes, integer quantities, positive totals, actor counts, capacity, and finite coordinates in range. Handle latitude or longitude zero correctly. Reject unexpected privilege, price and status overrides.
- [ ] Define one error envelope, including framework, validation, rate-limit and worker-facing errors returned over HTTP. Proposed codes are 400 for malformed input, 401 for missing or invalid credentials, 403 for denied operations, 404 for absent or concealed resources, 409 for conflicting state, 429 for throttling. Document the actual mapping.
- [ ] Show JWT authorization, headers, examples, test hooks, webhook signing, tracking instructions and failure responses at `/docs`. Verify the server URL there points at the deployed API.

### M2 · Lifecycle and idempotency

**Only legal transitions, explicit cancellation rules and idempotent creation.** Separate the payment flag, restaurant status, dispatch offer and rider assignment. The word “accept” is used for two different actions.

| From | To | Proposed actor and condition | Atomic side effect |
|---|---|---|---|
| No order | `PLACED` | Authorized customer, valid order and key | Save the total, key and creation response |
| `PLACED` | `ACCEPTED` | Owning restaurant after payment succeeds | Record acceptance time |
| `ACCEPTED` | `READY` | Owning restaurant | Commit one dispatch job with the transition |
| `READY` | `PICKED_UP` | Assigned rider after offer acceptance | Record pickup, retain the slot |
| `PICKED_UP` | `DELIVERED` | Same assigned rider | Release the slot once and close tracking |
| `PLACED` | `CANCELLED` | Owner customer or owning restaurant | Stop further processing, retain payment facts |
| `ACCEPTED` or `READY` | `CANCELLED` | Proposed restaurant or admin exception before pickup | Invalidate pending work and release any matching slot once |

- [ ] Enforce the exact normal sequence `PLACED → ACCEPTED → READY → PICKED_UP → DELIVERED`. Reject jumps, backwards moves, actions on terminal orders and post-pickup cancellations under the proposed policy. Publish the policy because the brief omits its details.
- [ ] Lock the order or guard the update with its current version. Write the history and any job in the same transaction. Concurrent READY requests must create only one logical dispatch. No failed action may leave a partial mutation.
- [ ] Require a non-empty `Idempotency-Key`. Enforce uniqueness on customer plus key in the database. Persist a fingerprint of normalized validated inputs. Equal requests reuse the original creation result, including after a lost response. A changed body under the same key gets a conflict. Another customer can use that key independently.
- [ ] Decide concurrent duplicates through a unique insert and transactional reread of the winner. A prior lookup alone cannot prevent two callers inserting. Roll back an incomplete creation so a valid retry can proceed.
- [ ] Document treatment of an already paid cancellation. Record that a refund would need handling without inventing an actual refund. A delayed success event must never revive a cancelled order.

### M3 · Location ingestion

**Store pings efficiently every 5 seconds. A rider silent for 60 seconds goes offline.**

- [ ] Authenticate the rider and match the path. Write the latest point with a server receipt time in UTC. Avoid synchronous routing or AI calls on the ping path. Ignore stale out-of-order updates if sequence information is available.
- [ ] Store longitude first when building the geographic point. Keep the API field names `lat` and `lng`. Use a spatial index on the current point and inspect the real query plan with representative data.
- [ ] Derive eligibility on reads. No known ping means offline under this design. For a known ping, `now - last_seen < 60 seconds` is online. At exactly 60 seconds exclude the rider immediately. Never wait for a scheduled cleanup to decide.
- [ ] Use an indexed radius filter around the restaurant, order by actual distance and then rider ID, and exclude full or ineligible riders. Recheck after acquiring the assignment locks. Do not confuse distance to pickup with distance to the customer.
- [ ] A new valid ping restores availability. A stale pending offer cannot be accepted under the proposed policy. If an already assigned rider loses signal, mark tracking stale and surface the issue to ops. Automatically duplicating the assignment would violate M4.
- [ ] Measure write latency, query plans, pool waits and database growth. Retain only the history needed for replay and diagnostics. Schedule bounded cleanup separately.

**Scale arithmetic.** 100 riders pinging every 5 s average 20 writes/s, or about 2,400 pings in 120 s. Synchronized riders can still arrive in bursts of 100. A full day of continuous pings from 100 riders would produce 1,728,000 writes. The 50,000 orders/day story averages about 0.58 orders/s. The evaluator’s 2.5 orders/s is over four times that daily average before counting status, offers, webhooks and tracking. These are estimates, not benchmarks.

### M4 · Dispatch and concurrency

**On READY, asynchronously offer to the nearest available rider in range. After 30 seconds without acceptance, move to the next rider. One order can have only one assigned rider. No rider may exceed capacity.**

#### Rules that must survive every race

| Invariant | Proposed enforcement |
|---|---|
| One accepted rider per order | Unique assignment on order ID plus a locked state check |
| At most one current offer per order | A partial unique index on pending offers, explicit expiry state |
| Reserved slots plus occupied slots never exceed capacity | Provision exactly one row per slot and reserve it transactionally |
| Pending offer never counts twice | Acceptance converts the same reservation into an occupied slot |
| Old work cannot undo newer work | Match the offer ID, order and generation before mutating or releasing |
| Dispatch cannot disappear after READY | Persist the job in the same transaction and retry safely after a crash |

#### Worker and acceptance sequence

1. **Enqueue.** The HTTP handler checks the actor and transition, commits READY and one durable job, then returns. No nearest search, offer creation, sleeping or waiting for the rider inside the request.
2. **Claim.** A background worker takes due jobs using a short lease. PostgreSQL’s `FOR UPDATE SKIP LOCKED` is an option for competing queue consumers. Commit the claim before domain work. Use a consistent lock order for mutations, e.g. order → rider → slot → offer. Re-read state after locking.
3. **Choose.** Ignore cancelled, completed, already assigned and already offered orders. Select the nearest fresh rider in range with a free slot who has not timed out in this pass. If a competing order filled that rider, recompute from current data. Skip locked *jobs* without silently skipping the nearest valid rider.
4. **Reserve.** In one transaction reserve the slot, write a pending offer, set `expires_at = issued_at + 30 seconds`, enqueue its expiry and record the event. Publish only after commit. Reserving early prevents one rider accumulating hundreds of unusable offers. The cost is holding a slot for up to the response window.
5. **Accept.** Read IDs, lock consistently, then validate the JWT, path, recipient, current offer, exact reservation, READY order, fresh rider and lack of prior assignment. Check actual database wall time **after lock waits**. Accept only when `now < expires_at`. Atomically convert the slot, insert the unique assignment, mark the offer accepted and record the event. A repeat cannot allocate another slot.
6. **Expire.** The timeout job follows the same locks. At or beyond expiry, change only the still-matching pending offer, release that reservation, record the failed rider and enqueue the next attempt. A stale job for a winning or superseded offer is a no-op. A delayed job never extends the 30-second deadline.
7. **Recover.** When nobody qualifies, leave the order READY and schedule bounded, delayed retries. Try the next eligible rider before recycling an exhausted candidate list. Wake retries when supply returns. Reclaim abandoned leases, use retry limits with an alert and recovery path, and monitor the oldest READY order. Avoid hot loops.
8. **Release.** Delivery or an allowed cancellation frees only the matching occupied or reserved slot in the same transaction. Keep assignment history. Do not clear a newer order's slot when an old request is retried.

**Boundary example.** An offer issued at 12:00:00 expires at 12:00:30. A request arriving at 12:00:29.900 that waits on a lock until 12:00:30.050 loses under this policy. A worker waking at 12:00:32 cannot extend it. PostgreSQL `now()` reflects transaction start, so use a current wall-clock reading such as `clock_timestamp()` at the decision point. Record the timestamp in a race test.

**Counterexample to practice.** Two workers both read “one slot free.” If each inserts an assignment based on the earlier read, both orders can succeed against capacity one. A unique order constraint alone also allows this because the orders differ. Lock and claim the same physical slot and re-evaluate eligibility under that lock. Prove both order uniqueness and rider capacity independently.

### M5 · Customer tracking and ETA

**The customer subscribes to their own order and receives rider movement, status changes and an ETA that updates.**

- [ ] Authorize ownership before opening `GET /api/orders/:id/track`. Return `text/event-stream`, flush immediately, send an initial snapshot and then status, assignment, location and ETA changes. Verify actual public proxy behavior, including buffering and idle timeouts.
- [ ] Use monotonically increasing per-order event IDs and committed events. Avoid a gap between the initial snapshot and subscription. On reconnect, use `Last-Event-ID` to catch up or send a current snapshot if history expired. Bound buffers, send heartbeat comments and release disconnected listeners.
- [ ] Before a rider is assigned, expose the actual status with unknown location. Never invent coordinates. On missing signal label the position stale and include the last observation time. End live location sharing at cancellation or delivery.
- [ ] Document bearer-authenticated streaming with a streaming HTTP client or `curl -N`. A browser client can use authenticated streaming fetch. Keep long-lived JWTs out of URLs.
- [ ] Recalculate ETA from remaining route legs on new pings and status changes. Before pickup, include rider → restaurant → customer plus any documented wait. After pickup, include only the remaining trip. For actual batching, include intervening stops. Return unknown when inputs are insufficient and zero on delivery.
- [ ] Decide an explicit travel-speed estimate and time units. Label the result an estimate. Explain how straight-line distance can miss road conditions. Do not claim live traffic information without a source.

**Example for a test.** With a chosen speed of 5 m/s and 60 s pickup time, 500 m to pickup plus 1,500 m to delivery gives 460 s. After pickup with 1,000 m left the estimate becomes 200 s. Use controlled coordinates and a tolerance. Movement away can increase an ETA.

Proposed SSE frame after pickup, followed by a blank line.

```text
id: 18
event: location
data: {"order_id":"o1","status":"PICKED_UP","rider":{"lat":12.973,"lng":77.596},"eta_seconds":200,"stale":false}

```

### M6 · Payment verification

**Verify the mock provider, reject forged and replayed events, apply success idempotently, and require payment before order acceptance.**

- [ ] Retain the raw request bytes on this route before JSON middleware changes them. Validate header syntax, timestamp and hex length. Check the allowed clock window in both directions. Use a standard HMAC-SHA256 library and a timing-safe comparison on equal-length byte arrays.
- [ ] After authentication, validate the shape, event ID, exact `payment.succeeded` type, known order, matching amount and eligible state. Use the same fixed money units as `total`. Reject malformed, negative, wrong-order and wrong-amount events without side effects.
- [ ] In one transaction lock the order, enforce event ID uniqueness and one settlement per order, update the payment flag once and record a success event. A crash must roll back the whole change. Ensure invalid requests cannot consume a legitimate event ID.
- [ ] A repeat of the exact event, even with a fresh signature, must have no second effect. The rubric explicitly says replayed webhooks are rejected. Proposed response is a documented 409 for a duplicate. A second event ID for the same paid order cannot create a second success.
- [ ] Guard the actual ACCEPTED transition against unpaid state even if a request arrives concurrently with the webhook. Never let the customer set a trusted `paid` field. Keep payment confirmation and dispatch separate.

### M7 · Grounded AI support

**Both customer questions must use real order data through tool calls. Never invent a status. Classify delay reasons for operations.**

1. Authenticate the caller and authorize the order server-side before giving a tool any context. If an order ID is absent and several orders qualify, ask which order. Do not expose another customer’s order through a question or model argument.
2. Have the model select an allowed read-only tool for order lookup. Bind actor identity and order scope in server code. For delay questions retrieve promised time, current time, stage durations, offer history and last observed ping. Keep the exact names configurable until confirmed.
3. Compute status, payment facts, ETA and classification evidence in code. Have the model interpret intent and explain known observations. Constrain the final response to verified fields, with a deterministic rendering fallback. Reject unsupported statements even if they sound plausible.
4. Record which tools ran and which facts supported the answer. Store or expose a reason code with order, stage, evidence time and confidence or unknown state through an admin-only view. No additional ops path is mandated. Keep credentials and unrelated personal data out of model inputs and logs.
5. If a tool fails, say the current state could not be verified. If only the model fails, a tool-backed template can communicate facts. Document degraded mode honestly. Demonstrate successful real model tool calls in the live deployment.

| Proposed ops label | Evidence required | Safe response |
|---|---|---|
| `NOT_LATE` | Current time is before the promised time and no stage budget has been exceeded | Give the estimate and explain that the promise has not passed. |
| `PREPARATION_DELAY` | Paid and ACCEPTED, preparation beyond configured budget | Report elapsed preparation time. Do not guess why the kitchen is slow. |
| `NO_ELIGIBLE_RIDER` | Overdue READY order, latest search found no eligible rider | Report the last search result and continuing dispatch. |
| `OFFER_TIMEOUT` | Overdue order with one or more recorded timeouts and no accepted rider | Report expired offers and whether another offer is pending. |
| `LOCATION_STALE` | Assigned rider has had no fresh ping for at least 60 s | State that the location is stale. Missing signal alone does not establish the cause of a delay. |
| `IN_TRANSIT_DELAY` | Picked up and past the delivery promise | Report elapsed time and latest ETA if available. Never infer traffic or weather. |
| `UNKNOWN` | No reliable promise, evidence missing or conflicting | Give only verified status and say the cause is unknown. |

**Grounding example.** If O1 is READY, two offers have expired and a third is open, a valid answer is “Your order is ready. Two offers expired without an acceptance. We’re waiting for a response to the next offer.” Claiming that the rider is stuck in traffic would contradict the assignment data. If O1 is already delivered or cancelled, answer from that terminal state before running delay logic.

## Verification

### Live smoke test in evaluator order

Use the deployed base URL from a fresh session. Exercise normal HTTP endpoints, with no database edits or manually running a worker. Each check records the response or a sanitized trace.

- [ ] **01** Open the root and `/docs` without a hosting login. Create two riders, one restaurant and two customers with the eval hook. Verify all array counts, tokens and capacities. Keep the second customer for privacy tests.
- [ ] **02** Ping R1 closer to the restaurant than R2. Keep both sending fresh positions. Create O1 as C1. Repeat the same key concurrently. Confirm one ID and one total. Reject a changed payload reusing that key.
- [ ] **03** Start C1’s SSE stream before assignment. Verify an initial status. C2 must be denied on GET, stream and support. A rider cannot ping as another rider.
- [ ] **04** Try premature ACCEPTED, wrong signature and wrong amount. Re-read O1 and confirm no mutation. Sign the correct raw body, post once and replay. Confirm only one success.
- [ ] **05** Use the restaurant token to accept and mark READY. Observe the queued job, then retrieve the first offer from the nearer rider’s list. Ensure the second rider cannot claim it.
- [ ] **06** Leave the first offer unanswered for 30 seconds while both riders keep pinging. Confirm it disappears, the next rider receives a different offer and the first rider's late accept fails.
- [ ] **07** Accept as R2. Ask “where is my order?” and compare with the order API. Mark PICKED_UP, move R2 closer, observe changed SSE positions and ETA, disconnect and reconnect. Verify parity between stream and GET.
- [ ] **08** Ask “why is it late?” with known evidence and with insufficient evidence. Check actual tool traces and the ops classification. Try a misleading question claiming it was already delivered.
- [ ] **09** Deliver and verify final status, single slot release and no later location leakage. Repeat with cancellation, no available riders and one rider silent for a full minute.
- [ ] **10** Restart the service with pending work, verify recovery, run both workload profiles and reproduce any bonus using public instructions. Redact tokens before saving output.

### G1 · Race integration tests

Use a real database and queue, separate connections, synchronized starts and at least two independent worker loops in a controlled environment. Mock time for fast boundary tests where appropriate. Repeat a representative subset against real wall time and the deployed service. These are proposed cases derived from the rubric. The organizer’s exact hidden tests are unknown.

| ID | Arrange and race | Assertions after all transactions finish |
|---|---|---|
| T01 | Many creates with identical customer, key and body | Exactly one order, all successful retries identify it. Different customer isolated. |
| T02 | Duplicate READY transitions and multiple workers claiming the same order | One logical dispatch, at most one pending offer, no duplicate assignment. |
| T03 | One offer accepted repeatedly in parallel, including a different rider’s token | Only the recipient wins, exactly one assignment and one occupied slot. |
| T04 | Two eligible orders contend for the last slot. Repeat with capacity two and three orders. | Occupancy never exceeds capacity. Unserved work remains recoverable. |
| T05 | Accept immediately before expiry, exactly at expiry, after expiry and after waiting on a lock | Pre-expiry decision can succeed. At or after 30 s it cannot. A stale timer cannot clear the winner. |
| T06 | Cancel against dispatch, accept and pickup | One legal sequence wins. No active reservation on a cancelled order. No post-pickup cancellation under this policy. |
| T07 | Overlapping payment retries, new event ID for a paid order, early restaurant acceptance | One successful settlement, no unpaid acceptance or second success. |
| T08 | Silent rider at 59.999 s and 60 s, recovered ping, equal distances, outside radius | Correct cutoff, nearest eligible rider, deterministic ties and no out-of-range offer. |
| T09 | Kill worker after READY, after claim, after writing an offer and before acknowledging work | No lost orders, duplicate offers or stranded reservations after recovery. |
| T10 | Disconnect and reconnect tracking during assignment while a second customer tries to read | Owner converges to persisted state. No cross-order events. |
| T11 | Send bad JWT, tampered raw webhook, stale and future timestamps, wrong event type or amount | Stable error format and no protected state change. |
| T12 | Real support query for each major stage, false premise, missing data and a tool outage | Authorized tool usage, matching facts, explicit unknowns and no invented status. |
| T13 | No eligible riders, then new ping or newly released capacity | Queue makes progress without creating a replacement order or requiring manual retry. |

### G2 and the evaluator workload

| Profile | Riders | Orders | Duration | Purpose |
|---|---:|---:|---|---|
| G2 script | 100 moving | 200 | No duration specified | Reproducible good-to-have simulator |
| Evaluation rehearsal | 100 | 300 | 120 s | Reproduce the published dispatch workload and detect double assignment |
| Saturation test | 100 with capacity 2 | 300 | Hold deliveries, then release | Verify safe backpressure and recovery. Additional local test only. |

**Important capacity check.** 100 riders with capacity 2 provide **200 simultaneous slots**. If nobody delivers, 100 of 300 orders cannot hold slots at that moment. A correct implementation waits and retries. It must never invent capacity. A normal throughput run should simulate pickup and delivery to release slots. Do not assume the evaluator’s exact rider behavior or capacity beyond the provided hook example.

- [ ] Implement one script with profiles or arguments for base URL, seed, rider count, capacity, order count, load duration, movement interval and acceptance delays. Document a reproducible run for each profile. Keep credentials outside Git.
- [ ] Use the public actor hook, create customers and restaurants, move riders at 5-second intervals, create unique orders, sign their payments, drive them through READY, poll offers and accept through the real API. Model pickup and delivery. Keep riders moving until the run ends.
- [ ] For the rehearsal, aim for 300 actual READY transitions in the 120-second window. Report created, paid and READY separately. Include a steady run and a burst against nearby riders. Record results at 120 seconds and after a separate drain period. Distinguish unfinished orders from failed requests.
- [ ] Start with a deterministic all-eligible scenario to prove progress. Then inject duplicate calls, timeouts, slow consumers and offline riders. Check the database history or a trusted audit stream in addition to client responses. A final state alone can hide a transient breach.
- [ ] Fail the run on multiple accepted riders for an order, repeated assignment rows, any rider exceeding capacity at any instant, an accepted expired offer or a false success with no assignments. Flag unexpected 429s and 5xx responses. Report remaining work and its cause.
- [ ] Record p50, p95 and maximum READY-to-first-offer time, acceptance time, event lag and queue age. Separate rider response time from dispatch performance. The brief asks for seconds but specifies no exact percentile cutoff.

Proposed report format, to be populated from actual runs.

```text
commit / UTC timestamp / host / profile / seed / duration / capacity
created / paid / ready / offered / assigned / picked_up / delivered / outstanding
distinct orders assigned / duplicate wins / max per-rider occupancy / capacity violations
expired accepts / unexpected 429 / 5xx / ping failures / stream failures
READY-to-offer p50, p95, max / SSE lag p95 / backlog at 120 s / drain time
verdict / remaining problems / sanitized evidence path
```

## Extras

**No additional self-invented feature is required.** The three dashboard bonuses are below. The brief requires a bonus to work live to count. The suggested order balances build time, risk to core behavior and ease of showing proof. It is not an official ranking.

### B1 · Rate limiting — first choice

- [ ] Use a budget per verified actor and route group. Where identity is unavailable, use appropriately bounded limits. Avoid one global IP bucket that throttles an evaluator simulating 100 riders through one client. Share counters if running multiple instances.
- [ ] Keep pings, polling, webhook delivery, actor provisioning and support requests on separate budgets. Apply limits before expensive model calls. Use a consistent 429 response and a useful `Retry-After`. Document the actual policy and reset interval.
- [ ] Demonstrate a controlled burst on a cheap endpoint until one actor is throttled, success for another actor, and normal access after reset. Re-run 300 orders with limits enabled. Do not grant an evaluator-specific bypass.
- [ ] Save the live request sequence and response headers. A configured library that never enforces a limit is insufficient evidence.

### B2 · Two orders on one route

- [ ] Start with two compatible orders at one restaurant, a rider with two slots and nearby drop-offs. Compare both delivery sequences and limit additional travel or delay. Document the threshold as a policy.
- [ ] Record an explicit route, stop order and individual work for each order. Use the existing capacity and unique-assignment rules. Handle one cancellation or delivery without freeing the other slot.
- [ ] Demonstrate one route, two orders, per-order ETAs, private customer streams, and rejection of a third order at capacity. Merely permitting two independent assignments does not demonstrate routing.
- [ ] Reject batching when it would skip the nearest eligible rider or break a confirmed ETA guarantee. Keep the plain dispatcher working.

### B3 · Surge-aware assignment

- [ ] Define a measurable demand signal per zone, e.g. unassigned READY orders relative to fresh free slots. Handle zero supply explicitly. Document the threshold and recovery rule.
- [ ] Adapt retry priority or the permitted search radius up to a documented ceiling as demand rises, while preserving nearest eligible selection, expiry and capacity. Avoid expanding beyond any organizer-specified limit. Never silently change prices.
- [ ] Compare identical seeded workloads with the policy off and on. Show the changed assignment decision, wait time, distance and invariant counts. Disable it if the trade-off harms the required behavior.

**Cut line.** If time slips, drop B3, B2 and cosmetic UI first. Retain the state checks, payment verification, dispatch tests, tracking, grounded support, real deployment and walkthrough rehearsal. No evidence supports points for referrals, GitHub stars, a particular AI vendor, a pitch deck or unnecessary infrastructure.

## Build schedule

Working plan from **22 December 2026**, assuming the earlier deadline. Times below are internal targets in IST. The dashboard’s “5 days”, “21–27 Dec” and countdown are inconsistent. Record real progress during the available days. Never backdate commits.

| Date | First objective | End-of-day proof |
|---|---|---|
| Tue 22 Dec | Fresh public repo after unlock, deployment skeleton, schema, actor hook, auth, `/docs`, create and payment path | A fresh customer can place and pay on the public host. Unpaid acceptance and duplicate create tests pass. |
| Wed 23 Dec | State transitions, PostGIS pings, job queue, nearest offers, reservations, expiry and acceptance | Two riders can compete safely. Show timeout and reassignment on the live host. |
| Thu 24 Dec | Pickup and delivery, SSE and ETA, support tools, ops labels, failure paths | One full order works live. Stream and AI agree with persisted state before and after pickup. |
| Fri 25 Dec | Finish G1 and G2, run 300-order rehearsal, fix failures, add B1 only if safe | Keep a real report and regression test. Re-run after the bonus. Draft both submission documents. |
| Sat 26 Dec | Freeze scope early, fresh-clone test, incognito checks, rehearse and verify final links | Aim to submit by 6 PM IST and take the walkthrough as soon as the portal permits. Save confirmation. |

**First coding session.** Choose a stack and host that support background jobs, streaming and the chosen spatial store. Create the first end-to-end slice with actor creation, one customer JWT, one valid order, a retried key and a denied cross-customer read. Deploy that slice immediately. It tests the most basic evaluator dependency before the harder dispatch work.

## Submission

**Dashboard** · Supply a public GitHub repository URL, a working live solution URL and three lines explaining what it does, how it works and what comes next. Maximum **600 characters** for the three lines combined. The AI interview starts from them. **Links lock when submitted.**

### Repository and authorship

- [ ] Create a **new public GitHub repo after the brief unlock**, stated on the dashboard as 21 Dec 2026, 12:00 AM IST. Use original in-window work. The folder and this document do not themselves establish the GitHub creation time.
- [ ] Build solo. One person, one account and one track. No team, copied or shared solution code or proxy interview. Any AI development tool is allowed. Understand every line and be able to explain the decisions yourself.
- [ ] Keep meaningful commits across the five development days requested on the dashboard. Preserve genuine history, including fixes. The organizer reviews it. Verify the final public repository URL opens signed out.
- [ ] Keep private credentials, access tokens, actual environment files, production keys and sensitive logs out of Git and its history. Scan the history before submission. Rotate exposed credentials if any are discovered.
- [ ] Confirm the declaration about public visibility, both required Markdown files, authorship and understanding only when accurate.

### README.md completion checklist

Retain the requirement record as a reference section. Before submission, put verified reviewer instructions at the top of this file. Replace planning examples with actual commands and supported behavior. Do not publish unverified claims.

| Required content | What a reviewer must be able to do |
|---|---|
| Setup | Clone the repo, install exact dependencies, start services, migrate and seed, launch the API and worker, open docs and run tests from a clean environment. |
| `.env.example` | Copy a committed placeholder-only environment template and understand each variable, which are required, units, safe defaults and how evaluation mode differs. |
| Test logins | Create synthetic actors, obtain fresh test tokens and exercise all roles including a safe, restricted admin demo. No personal account, real password or permanent privileged token required. |
| Feature status | See which M, G and B items are live, partial, missing or intentionally skipped. Include evidence and known limitations. |
| AI usage log | See tools used, tasks, changes accepted or rejected, verification and decisions owned by Abhishek. |
| API and tracking | Find the public root, `/docs`, authenticated examples, payment helper, SSE steps or documented WebSocket channel, exact tool names, and supported error responses. |
| Proof | Reproduce race tests, both loads, the bonus and one support answer. Identify commit, run conditions and results. |

**Proposed configuration inventory.** Choose final variable names with the code. Include placeholders for `DATABASE_URL`, `JWT_SECRET` or signing keys, `PAYMENT_WEBHOOK_SECRET`, `ENABLE_EVAL_ACTORS`, model credentials and model ID, public base URL, worker enablement, dispatch radius, speed estimates, rate-limit budgets and port. Document the 30 s offer and 60 s offline requirements. Do not let release configuration silently override those contract values.

**AI usage log starter.** This is the actual planning entry. Add only real work as it happens.

| Date | Tool and use | Human decision or check | Evidence |
|---|---|---|---|
| 22 Dec 2026 | Codex organized the pasted dashboard, examined public event sources and drafted this implementation guide. | Review the suggested design and unresolved assumptions before adopting them. No implementation or load result is claimed. | This README and the linked sources |
| Future entry template | Tool, goal and output | What I changed, rejected or verified, and why | Commit, test or observed failure |

### ARCHITECTURE.md completion checklist

- [ ] Include a readable diagram of the deployed API, worker, queue, payment boundary, data stores, SSE and AI tools. Clearly mark HTTP requests, background processing and event publication.
- [ ] Include the actual data model, relationships, schema constraints, geospatial index, idempotency keys, one-assignment and capacity guarantees.
- [ ] Trace one paid order, one late acceptance, one concurrent race, one recovery after worker restart and one support question. Identify the transaction boundaries.
- [ ] Explain trade-offs, bottlenecks, test evidence, privacy, deployment limits and how the system would evolve. Reconcile the diagram and examples with the shipped code.

### Live deployment

- [ ] Public HTTPS base URL opens in incognito without hosting protection. Provide a helpful root response linking to `/docs`. Verify documented paths under the exact submitted origin. Avoid a temporary tunnel, localhost or a link requiring the builder’s laptop.
- [ ] Confirm the latest migration, persistent data, spatial capability, worker, expiry processing, model access and event stream all work on that host. Verify the evaluator flag and designated mock payment value. Check the clock and model quota.
- [ ] Confirm normal traffic and the documented load do not hit inappropriate limits. Verify the worker continues with no active browser. Test a restart and a quiet period followed by a fresh request.
- [ ] Ensure hosting, database, model budget, certificates and uptime last **through 31 January 2027**. Monitor HTTP health, oldest job, worker heartbeat, webhook failures and stream health. A green home page alone cannot prove working dispatch.
- [ ] On the final deployed commit run the smoke test, capture evidence, try both URLs from a clean session and check that the three lines match the actual feature list. Save the submission confirmation and follow the interview prompt.

### Three-line submission draft

Use only if these statements are true of the final deployment. Change line two if the implementation differs. Replace line three with the highest-value remaining improvement if routing is already shipped.

```text
Tomato Live dispatches paid, ready orders to nearby riders and gives customers live tracking, ETA and order-specific AI answers.
A queue worker reserves rider slots in PostgreSQL, expires unanswered offers after 30 seconds and streams committed updates over SSE.
Next I would compare road-based ETAs with actual delivery times and use the results to improve two-order routing.
```

## Walkthrough

**Dashboard** · The walkthrough is 50% of the result and described as 20 minutes. The [rules](https://acciojob.com/aiopen/rules) describe one 15–20 minute attempt after submission with camera and microphone. Test both devices, connectivity and the environment beforehand. Have a clear explanation of the shipped code. The schedule below is for rehearsal. The actual order of questions may vary.

| Rehearsal time | Demonstrate | Evidence to know |
|---|---|---|
| 0–2 min | Describe Tomato’s business problem and your three submission lines | One order ID traced end to end |
| 2–5 min | Explain module boundaries, JWT roles, duplicate creation, payment gating and READY enqueue | Actual handler, transaction and unauthorized response |
| 5–10 min | Demonstrate nearest selection, races, slot lifecycle and late acceptance | Database constraint, lock order and failing-then-passing regression |
| 10–13 min | Explain location scale, stale riders, SSE reconnect and ETA | Query plan, ping workload and two different ETA events |
| 13–16 min | Show tool calls and one case where support must admit uncertainty | Tool trace, status comparison, delay classification |
| 16–20 min | Discuss AI assistance, verification, real breakage, results and one limitation | AI log, measured counts, changes made and next improvement |

### Three questions explicitly named by the dashboard

1. **How do you prevent double assignment?** Explain the two distinct problems. Two riders may try for the same order, and multiple orders may compete for the same rider. Point to the database guarantee for each, the transaction converting a reservation, and a parallel test. Explain why a process-local flag fails with multiple workers.
2. **What happens when a rider accepts after timeout?** Walk through the persisted deadline, post-lock check, rejection without mutation and next eligible rider. Explain why the order remains safe when the expiry worker is delayed or an old job is retried.
3. **How do location writes scale?** Start with 100 ÷ 5 = 20 pings/s on average, mention synchronized bursts, show the current-row update and spatial query, and discuss how freshness works without a cleanup timer. Use measured latency and explain when a separate hot store would be worth its cost.

**Other practice prompts.** What failed in the first real run? Which test would have caught it earlier? What did AI suggest that you changed, and how did you verify the correction? Which decisions stay in deterministic code? What happens if the model, worker or gateway goes down? Can 100 riders carry all 300 orders simultaneously? State actual limits and avoid invented results.

## Research

Reviewed on **22 December 2026**. Use the exact account-specific brief for Tomato. Public promotional examples are useful context for how the organizer evaluates ability. They define no additional Tomato endpoints or features.

| Source | What it establishes | How it affects the work |
|---|---|---|
| Abhishek’s supplied Round 2 dashboard text, headed “Tomato Live” | Individual shortlist, Backend Build, 27 Dec deadline, M1–M7, G1–G2, hooks, scoring, live-link conditions, submission form and named walkthrough questions | Primary product and scoring reference. This file captures its actionable contents. |
| [AccioJob event page](https://acciojob.com/aiopen) | Registration and qualification, level descriptions, 21–27 Dec timeline, sample Backend Build challenge, outcomes and awards | The public microVM problem is a sample. Its duplicate and failure cases suggest useful test habits. Its 500 ms target and Scale dashboard do not transfer to Tomato. |
| [AccioJob contest rules](https://acciojob.com/aiopen/rules) | Earlier cutoff, independent work, history review, interview conditions, scoring dimensions, fair play and recheck window | Prioritize original work, live reliability, sound AI decisions and clear explanations. Preserve proof of choices and fixes. |
| [AccioJob’s Unstop event listing](https://api.unstop.com/hackathons/india-ai-open-2026-free-ai-talent-contest-for-students-and-engineers-acciojob-1820502) | Earlier published schedule, single attempt and precedence of event rules in conflicts | Protect against the earlier deadline. No pitch deck required. |
| [Organizer’s December explainer](https://www.youtube.com/watch?v=ZmsEwJyAoIs) | Public description emphasizes defending engineering choices and explaining what failed | Keep a real bug reproduction and fix. Treat launch dates as historical context. |
| [Earlier sample Round 2 page](https://testingauth.acciojob.com/aiopen/sample-brief.html) | Illustrates how a different track separates model decisions, deterministic rules and failure analysis | Helpful for rehearsal only. Ignore its task-specific data and editing policy. The current dashboard says links lock on submission. |

### What happened before and what follows

- **Before Round 2.** Registration and track selection are over. Round 1 tested fundamentals for the selected level. The public pages show 12–13 December for that test and Abhishek’s dashboard shows 12–15 December. Both place results and unlock on 21 December. Abhishek is already shortlisted. No Round 1 retake, new registration or switch to Scale is part of this task.
- **Earlier editions and tips.** No substantiated previous India AI Open Tomato winner, official prior-year solution, hidden point scheme or published exact hidden-test suite was found in the reviewed public material. That does not establish that no earlier event existed. The strongest available clues are the published rubric, exact hooks, walkthrough prompts and organizer emphasis on independently verifying AI output.
- **What gives an edge.** Show that concurrent retries really occurred, that useful work completed, and that no capacity or ownership rule broke. A single dated regression with a reproducible failure, fix and explanation can support the engineering evidence and walkthrough. It carries no separately promised bonus.
- **Results and hiring.** Results are scheduled for 11 January 2027, with company interviews from 12 January for roles the candidate applies to. The rules mention a 48-hour recheck window after results. Keep the report and evidence. Level-specific evaluation and the event page’s overall top-20 cash leaderboard are separate descriptions. ₹1.2 lakh is the total advertised cash pool. Referral rewards and portfolio promotions are separate from Tomato scoring.

### Update record

| Date | Change | Still open |
|---|---|---|
| 22 Dec 2026 | Converted the dashboard into one working checklist. Recorded the public deadline conflict and made the earlier date the planning target. | Confirm tool names, any additional schemas, interview timing and bonus interpretation if clarified. All software evidence is pending. |

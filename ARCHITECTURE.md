# How Tomato Live dispatches a paid order

The [public deployment](https://tomato-live-backend-lilac.vercel.app) runs FastAPI and a private Vercel Queues subscriber alongside Neon in the same region. Local development runs the same order and dispatch code with two worker threads and SQLite. The browser is an optional client. Each action in its accelerated demo calls the same API available to the evaluator.

```mermaid
flowchart LR
    C[Customer] -->|JWT| A
    S[Restaurant] -->|JWT| A
    R[Rider] -->|JWT and pings| A
    E[Evaluation client] -->|Synthetic actors| A
    P[Mock provider] -->|Signed bytes| H[Webhook verifier]
    H --> A[FastAPI]
    A --> O[Order and identity checks]
    A --> L[Latest locations]
    A --> I[Intent classifier]
    I --> T[Order-scoped read tools]
    T --> D
    O --> D[(Neon or local SQLite)]
    L --> D
    A -->|Wake after READY commits| Q[Vercel Queues]
    Q -->|Private subscriber| W[Dispatch and expiry worker]
    D -->|Due jobs| W
    W -->|Offers and reservations| D
    D -->|Committed event history| G[SSE stream]
    G -->|Status, position, ETA| C
```

## Module map

| Area | Where to read it |
|---|---|
| Process startup, worker lifetime, OpenAPI, endpoints and SSE | [Entry point](tomato/__main__.py), [HTTP handlers](tomato/api.py) |
| JWT, webhook signature and sliding windows | [Authentication](tomato/auth.py) |
| Validation, pricing, order rules, payment and isolation | [Schemas](tomato/models.py), [Order domain](tomato/orders.py) |
| Tables, constraints, projections, ETA and event records | [DDL](tomato/schema.sql), [DB helpers](tomato/db.py) |
| Offer selection, timeout, next candidate, acceptance, shared routes and release | [Dispatcher](tomato/dispatch.py) |
| Order questions and ops classification | [Support](tomato/support.py) |
| Interactive client and automation | [Tracker](tomato/index.html), [Simulator](scripts/simulate.py), [Tests](tests/) |

## Vercel and Neon

The [queue table in Neon](tomato/neon.sql) is authoritative. The READY handler commits the order, event and dispatch job before sending an order ID to Vercel Queues. A [private subscriber](worker.py) runs the decision in a different invocation. It can finish expiry and try the next candidate in a single invocation with a separate atomic transaction for each job. If work remains, it publishes a delayed wakeup for that deadline. No function sleeps for the 30-second acceptance period.

- **Duplicates.** Notifications may arrive more than once. The [consumer](tomato/cloud.py) checks due work under the pickup and order locks. If another invocation won, the consumed job is gone. Delayed notifications for accepted or cancelled work have no effect.
- **Crash recovery.** A failed database transaction rolls back the job deletion and mutation. Vercel can redeliver a failed callback. For a failure between committing READY and publishing, rider inbox polls can also detect overdue jobs in their own fleet and issue deduplicated wakeups. Polling never performs dispatch inside an HTTP request. An interrupted publish with no subsequent rider polls may stay pending. After 30 minutes without supply, automatic wakeups stop for abandoned demo orders. A returning rider's inbox can still wake the durable job.
- **Concurrent writers.** Creation takes a transaction-level advisory lock on the customer and key. Dispatch locks the restaurant row, then the order row, then the candidate rider. A targeted delivery waits for its pickup lock to avoid repeatedly deferring work. A general queue scan skips busy pickups. Payment and early preparation need only the individual order lock. A transaction-scoped rider lock serializes competing pickups for the same slot. Availability, coordinates and freshness are checked again under that lock. Pings take only the rider lock. Unique indexes protect current offers, reserved slots and accepted assignments.
- **Connections.** Each runtime uses a bounded [connection pool](tomato/neon.py) with prepared statement caching disabled for Neon's pooled endpoint. Reads use consistent snapshots. SSE releases its connection between polls. The support route shares a per-customer 60-second limit in Neon across API instances.
- **Trade-off.** An on-demand worker avoids the idle compute cost of a continuously provisioned process. It adds publication and queue latency. The acceptance handler enforces the stored deadline independently of when the timeout worker runs.

## Data ownership

```mermaid
erDiagram
    ACTORS ||--o{ ORDERS : places_or_prepares
    ACTORS ||--o| LOCATIONS : pings
    LOCATIONS ||--|| GEO : indexes
    ACTORS ||--o{ SLOTS : owns
    ORDERS ||--o| PAYMENTS : settles
    ORDERS ||--o{ OFFERS : receives
    ORDERS ||--o| ASSIGNMENTS : wins
    ORDERS ||--o| SLOTS : holds
    ORDERS ||--o{ JOBS : schedules
    ORDERS ||--|{ EVENTS : records
    ORDERS ||--o{ SUPPORT_LOG : explains
    ORDERS ||--o{ OCCUPANCY : audits
```

| Records | Invariant |
|---|---|
| Actors | A seed call assigns one random scope. Customer, restaurant and rider IDs are server-generated. Different calls cannot share dispatch supply or place orders with one another. The operator JWT is minted locally. |
| Orders | Price is stored once in paise. A unique customer and key identify the creation attempt. The input fingerprint and first event preserve replay behavior. Payment, fulfillment stage and assigned rider have separate fields. |
| Payments | Unique provider ID and unique order ID prevent reused events and second settlements. The payload must match the order total. |
| Locations and geo | The latest point is unique by rider. Neon uses a GiST index on longitude and latitude. Local insert, update and delete triggers synchronize a SQLite R*Tree. Freshness uses server timestamps. |
| Jobs and offers | At most one queued dispatch per order and one expiry per offer. A partial unique index permits only one pending offer per order. |
| Slots and occupancy | Capacity sets the number of rows. An order can occupy only one row. Every change from FREE to RESERVED to OCCUPIED and back is audited in transaction order. Expiry and cancellation can free a reservation directly. |
| Assignments | One retained row per order, one unique offer. Finishing a trip records completion and releases capacity without deleting history. |
| Events | Globally increasing IDs ordered within each order. A transaction persists the new order view alongside the mutation. SSE reads committed rows only. |
| Support log | Order, reason label, tool names and timestamp. Raw questions and tokens are excluded. |

## Transaction boundaries

1. **Creation.** Normalize validated inputs and acquire the customer/key lock or local writer lock. Resolve the customer and key pair, compare its fingerprint, then replay the first event or insert a PLACED order and its event. The uniqueness constraint is the final guard against duplicate inserts. An altered request returns 409.
2. **Payment.** Verify the original request bytes against the signed timestamp and reject excessive skew. In a write transaction, check order, amount, existing settlement and provider ID. Insert the payment, mark paid and append an event. The restaurant must still explicitly accept. Declined events leave the order unchanged.
3. **Preparation.** The owning restaurant advances to ACCEPTED after payment and then READY. The READY write, event and job share one commit. The HTTP handler returns without searching for riders.
4. **Dispatch.** Workers probe the due-time index. They use row locks on Neon and `BEGIN IMMEDIATE` on SQLite before deleting a job. Matching, reservation, offer, expiry job and event commit together. A dead process rolls back the job deletion and reservation.
5. **Acceptance.** Under the same write boundary, verify the recipient, pending state, wall time, freshness, order and exact reservation. Convert the existing slot, insert the assignment and remove stale work. Concurrent callers can observe only one win. A worker and a client cannot both decide from the same stale snapshot.
6. **Timeout.** An offer expires at issue time plus 30 seconds. A request that waited for the writer lock until that instant loses, even if the expiry worker has not run. The expiry job changes only its matching pending offer, frees that reservation and queues the next attempt. A superseded timer cannot release later work.
7. **Delivery.** The assigned rider alone can advance READY to PICKED_UP to DELIVERED. A terminal transition releases the matching slot, cancels further jobs and emits the final view. Later pings never reach completed orders.

### Cancellation policy

Customers can cancel their own PLACED orders. A restaurant can cancel its orders before pickup, and operators can cancel before pickup as an exception. No cancellation occurs after pickup. The mock environment preserves prior payment facts. A real provider would need a separate refund workflow.

## Selection and scale

- The first ping makes a rider eligible for the next 60 seconds. A rider silent for exactly 60 seconds is offline even if the old row remains in the index. Lost signal after assignment does not create a second assignment.
- Start with a latitude/longitude bounding rectangle around the restaurant. Near a pole or date line, widen longitude safely. Apply exact great-circle distance to eliminate corners. Choose a free slot using the fewest failed attempts for this order, then nearest distance, then actor ID. Expired riders cool down for two seconds.
- If no rider qualifies, retry in 0.5–3 seconds. The service retains pending work across restarts. Local health flags delays over 30 seconds. Cloud health reports queue age. Verify actual queue activity with a synthetic order. Recovery from a permanently invalid job needs operator investigation.
- **Surge** activates when at least two unoffered orders at the pickup exceed the free local slots. That waiting group may search to twice the normal radius. New waves are evaluated afresh. The ordinary radius defaults to 5 km. Neither pricing nor capacity changes.
- **Batching** evaluates both stop orders for two unpicked assignments with the same rider and restaurant. Require drops within 1 km, at most 750 m extra travel for the second stop, and feasibility against both promises. A shared route ID and stop numbers drive ETA. If one order closes, the other becomes stop one. Stop order is advisory, so independent delivery confirmations remain valid.
- One hundred riders at five-second intervals average twenty writes per second, with bursts of one hundred. On SQLite, a small reader pool and one application writer avoid opening connections for every request. Two worker connections also write through the database’s lock. This serializes mutations across threads. It bounds throughput and requires a single machine with a shared local database. Running independent instances with separate files would break correctness.

## Tracking and support

The owner gets an initial order snapshot and cursor from one read transaction. The event stream then reads newer commits about every 200 ms locally or 250 ms on Vercel. An authorized `Last-Event-ID` replays missed events. An unknown cursor resynchronizes with the current snapshot. Heartbeats keep idle streams open. A stale observation hides coordinates and ETA, and the next ping restores them. Completed orders have ETA zero. The stream closes at terminal state or JWT expiry.

Travel estimates use straight-line distance at 5 m/s. Before pickup, include rider to restaurant, a 60-second handoff and remaining stops. After pickup, estimate from the current rider point. An absent position leads to an unknown ETA. The 30-minute promise and 15-minute preparation budget are prototype policies. Real road and kitchen data would improve both.

The support path checks ownership before inference. A small local two-class multinomial naive Bayes model learns word likelihoods from 40 example utterances. It chooses a status or delay lookup. The application binds both tools to the authorized order. `get_order_snapshot` supplies current facts, and `get_delay_evidence` adds stage timing and offer outcomes for active delay questions. Deterministic response templates protect status, ETA and reason. The model cannot change an order or choose another ID. Unknown causes remain unknown. The admin endpoint classifies current orders even before a customer asks.

## Boundaries and operations

- Use only synthetic data and the designated mock fixture. That publicly specified test value is known to every tester. Anyone with it can sign mock events. Never process real payments or copy the fixture into JWT configuration.
- JWTs expire after 24 hours. TLS belongs at the hosting edge. The operator must protect the private environment and the admin command. Per-process rate limits reset on restart. The cloud support limit also persists in Neon. Long-lived streams can hit the host's request duration limit before token expiry. Resume with the last event ID or fall back to fresh API reads.
- SQLite WAL mode and a persistent local volume support crash recovery. No replication or automated failover is provided. Back up using SQLite's backup API, monitor disk growth, and manage retention for events and synthetic actors. Keep logs free of tokens.
- For higher traffic, add shared event fan-out, distribute the remaining per-instance rate limits and measure contention at popular pickups. Confirm the same invariants with the existing audit and workload generator before switching traffic.
- The [evidence folder](evidence/) contains separate local and public HTTP rehearsals. A completed test does not establish future uptime.

# Tomato Live architecture

The restaurant’s READY request commits a job with the order. A background worker chooses a rider. The database holds the offer, deadline and capacity reservation even if the worker stops.

## Request and event flow

```mermaid
flowchart LR
    C[Customer] --> A[FastAPI]
    K[Restaurant] --> A
    R[Rider] -->|Locations and offer responses| A
    P[Mock payment provider] -->|Signed webhook| A
    A -->|Authorized transactions| D[(Neon)]
    A -->|Order ID after READY commit| Q[Vercel Queues]
    Q --> W[Private dispatch worker]
    W -->|Claim job and reserve slot| D
    W -->|Schedule expiry or retry| Q
    D -->|Order events| S[Customer SSE stream]
    S --> C
    A --> T[Support intent classifier]
    T -->|Order-scoped tools| D
```

[FastAPI](tomato/api.py) handles HTTP and tracking. On Vercel, [the subscriber](worker.py) receives queue messages independently of the API. Locally, two dispatch threads poll SQLite for due jobs. Both modes use the same [order rules](tomato/orders.py) and [dispatcher](tomato/dispatch.py).

## Data model

```mermaid
erDiagram
    ACTORS ||--o{ ORDERS : places
    ACTORS ||--o| LOCATIONS : reports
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

| Tables | Invariant |
|---|---|
| `actors`, `locations` | One isolated scope per evaluation call. Each rider has one latest location with a server receipt time. |
| `orders`, `payments` | Unique customer and idempotency key. A fingerprint detects changed input. The first event preserves the creation response. A payment event ID and an order can each settle once. |
| `jobs`, `offers` | A due-time index supports retries. Unique indexes limit each order to one queued dispatch and one pending offer. Each expiry references one specific offer. |
| `slots`, `assignments`, `occupancy` | One physical slot per unit of capacity. One accepted assignment per order. The audit records reservation, conversion and release. |
| `events`, `support_log` | Events persist snapshots and replay cursors. Support logs record a reason, tool names and time, excluding raw questions and tokens. |

See the complete [Neon schema](tomato/neon.sql) and [SQLite schema](tomato/schema.sql).

## Order lifecycle

1. **Place and pay.** A customer creates a `PLACED` order. [Webhook verification](tomato/auth.py) checks the exact request bytes and timestamp. Settlement validates the amount and event ID. A verified payment permits restaurant acceptance.
2. **Prepare.** The restaurant moves the order to `ACCEPTED`, then `READY`. The transaction writes the order, event and job together. After commit, the API sends an order ID to the queue.
3. **Offer.** The worker checks the due job, ranks eligible riders and changes one free slot to `RESERVED`. It stores the offer, expiry job and event in the same transaction. An interrupted transaction rolls back the entire change, including the job deletion.
4. **Accept or expire.** After acquiring locks, the handler checks recipient, freshness, reservation and server time. At 30 seconds the offer is closed, even if the timeout worker is delayed. Acceptance changes the slot to `OCCUPIED`. Expiry frees only the matching reservation and queues the next attempt. The order remains `READY` until pickup.
5. **Deliver.** Only the assigned rider can mark `PICKED_UP` and `DELIVERED`. Delivery frees the slot, ends location sharing and closes the stream. A customer may cancel a `PLACED` order. The restaurant or admin may cancel before pickup. Cancellation also releases pending work. The mock preserves payment history and omits refunds.

## Concurrency and failure handling

- **Two riders competing for one order.** A pending-offer constraint and unique assignment per order protect the winner. Late or repeated accepts return a conflict. Concurrent order creation uses a transaction-scoped lock on the customer and key in Neon.
- **Two orders competing for the last slot.** Dispatch takes the pickup lock, the order lock and then the rider lock. It rechecks availability, freshness and position before reserving. Competing restaurants share the same rider lock. A location write needs only that rider lock.
- **Lost or repeated notifications.** [Queue messages](tomato/cloud.py) contain only the order ID. The due job in Neon determines the action. Duplicate callbacks can safely find no work. If publishing after READY fails, subsequent rider inbox polls can republish overdue jobs in that fleet. Without another poll, a missed publication can stay pending.
- **No supply.** The worker retries with bounded delays. Cloud dispatch wakeups stop after 30 minutes for an unmatched order. The durable job remains available when a rider returns and polls. Offer expiry continues independently.

## Location, tracking and support

At the evaluation cadence 100 riders generate about 20 pings per second on average. Neon uses a GiST point index and SQLite uses an R*Tree. A bounding box narrows the search before great-circle distance ranking. An unreported or 60-second-old location is ineligible. An expired candidate gets a short cooldown and untried riders take priority.

The [tracking projection](tomato/db.py) estimates travel at 5 m/s plus a 60-second pickup allowance before collection. It includes earlier stops on a shared route. A stale point hides location and ETA. The SSE endpoint takes a snapshot, replays committed events after a valid `Last-Event-ID`, and sends idle heartbeats. It releases the database connection between reads. An unknown cursor resynchronizes with a snapshot.

[Support](tomato/support.py) chooses read-only tools after the API verifies order ownership. The 30-minute delivery promise and 15-minute preparation budget are demo policies. Operators see preparation, no-rider, timeout, stale location and in-transit labels, plus `NOT_LATE` and `UNKNOWN`. A missing signal alone cannot establish the cause of a delay.

## Bonus behavior and trade-offs

| Decision | Benefit and limit |
|---|---|
| Two-stop batching | Two uncollected orders at one restaurant can share a route. Drops must be within 1 km, add at most 750 m to the second trip and meet both promises. Stop order guides ETA. Actual road traffic is outside this model. |
| Surge-aware search | When at least two waiting orders exceed free local slots, their search radius can double from 5 km to 10 km. This increases potential travel while preserving capacity and price. |
| Rate limiting | A shared Neon window enforces 30 support questions per customer per minute. Other route counters are process-local and reset on restart. Excess requests receive 429 and `Retry-After`. |
| Local SQLite vs managed Neon | WAL and a single SQLite writer make local races reproducible on one host. [Neon connections](tomato/neon.py) support multiple instances and row locks, with network and queue latency. |
| SSE over persisted events | Reconnects can replay history. Long-lived streams may reach the host duration limit. Database reads grow with active streams, so high fan-out needs separate measurement. |

## Deployment

1. Link a dedicated Vercel project to the repository and connect Neon in the same region. The [Vercel configuration](vercel.json) serves [the API](app.py) in `iad1`. [pyproject.toml](pyproject.toml) registers the queue subscriber.
2. Set `TOMATO_CLOUD=true`, `ENABLE_EVAL_ACTORS=true`, a fresh private `JWT_SECRET` and the designated synthetic `PAYMENT_WEBHOOK_SECRET` from the [README](README.md#local-setup). Neon supplies `DATABASE_URL`. Never put personal data or real payment credentials into this public test deployment.
3. With the virtual environment active, initialize the dedicated schema once with `vercel env run --environment production -- python -m tomato.neon`. Deploy with `vercel deploy --prod`.
4. Check [health](https://tomato-live-backend-lilac.vercel.app/health) for `storage=neon`, `workers=queue` and `evaluation=true`. Confirm an actual delivery to verify the worker. `oldest_due_seconds` includes all overdue work. `active_oldest_due_seconds` excludes dormant dispatches, which are counted in `dormant_dispatch_jobs`. A returning fresh rider makes that fleet’s overdue jobs active again. Expiries always count as active.

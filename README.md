# Loyalty Points

Backend for a retail loyalty program — REST API + CLI, Python + Postgres.

Implements the assignment in full: **earn**, **redeem**, **balance**, **12-month
expiry**, **tier status** (Silver / Gold / Platinum), **refunds**, **redemption
order** (oldest-first / FIFO), and a **CLI** alongside the REST API.

## Stack

- **Python 3.11+**, managed with [`uv`](https://docs.astral.sh/uv/)
- **Postgres** (Homebrew `postgresql@16`)
- **`psycopg2`** for DB access — no ORM
- **`pydantic`** + **`pydantic-settings`** for request/response validation
- **`tenacity`** for bounded retry on optimistic-concurrency conflicts
- **`http.server`** for REST — no Flask/FastAPI
- **`argparse`** for CLI

KISS by design: stdlib first, minimal external deps.

## Quickstart

Requires [Homebrew](https://brew.sh). Everything else is bootstrapped.

```bash
make init       # installs Postgres + uv, creates DB, syncs deps, creates tables
make run        # start the REST API on http://127.0.0.1:8080
make smoke-test # end-to-end test against a live DB (also great as a usage demo)
```

Useful targets:

| Target | Description |
| --- | --- |
| `make init` | One-shot first-time setup |
| `make run` | Start REST server (`HOST`, `PORT` overridable) |
| `make cli ARGS="..."` | Run a CLI subcommand (see below) |
| `make smoke-test` | End-to-end HTTP smoke test with assertions |
| `make psql` | Open a psql shell |
| `make db-reset` | Drop + recreate + re-initialise (destructive) |
| `make postgres-stop` | Stop the brew Postgres service |

## CLI

The CLI is a thin client over the REST API. Start the server first
(`make run`), then in another shell:

```bash
uv run points rewards-add  --reward-id=coffee --name="Free Coffee" --points=50
uv run points rewards-list
uv run points earn         --customer=alice --tx-id=order-123 --price=80
uv run points balance      --customer=alice
uv run points redeem       --customer=alice --reward-id=coffee
uv run points refund       --customer=alice --tx-id=order-123 --amount=10
```

`--url` (or `LOYALTY_URL`) overrides the default `http://127.0.0.1:8080`.
All commands accept an optional `--timestamp` (ISO-8601) for testing time-based
behaviour like expiry.

## REST API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/rewards` | Add (or upsert) a reward |
| `GET`  | `/rewards` | List the reward catalog |
| `POST` | `/customers/{customer_id}/earn` | Record a purchase / earn points |
| `POST` | `/customers/{customer_id}/redeem/{reward_id}` | Redeem a reward |
| `GET`  | `/customers/{customer_id}/points` | Balance + tier + tier expiry |
| `POST` | `/customers/{customer_id}/refund/{transaction_id}` | Refund a purchase |

Bodies and query strings are validated with Pydantic; errors return JSON with
an `error` field and a 4xx status.

Every endpoint that involves time accepts an optional `timestamp` (in the
body for writes, query string for reads). It defaults to "now" and is
primarily an affordance for tests and demos — back-dating earns/redeems and
querying historical balances would otherwise require waiting actual
calendar time to exercise expiry and tier rollover.

The full schema lives in [openapi.yaml](openapi.yaml) — paste it into
[editor.swagger.io](https://editor.swagger.io) for an interactive view, or
serve it locally with e.g. `npx @redocly/cli preview-docs openapi.yaml`.

## Layout

```
loyalty/
  cli.py         # argparse-based CLI client
  server.py      # http.server-based REST entry point
  _router.py     # singleton Router shared by server + decorators
  decorators.py  # @get / @post — wires handlers to the router and parses I/O
  handler.py    # HTTP handler functions, one per endpoint
  data.py        # business logic + SQL (earn/redeem/refund/balance)
  sql_client.py  # thin psycopg2 wrapper, transaction context manager
  exceptions.py  # HTTPException, BadRequest, NotFound, Conflict
scripts/
  init.py        # creates tables (idempotent)
  smoke_test.py  # end-to-end test against the live HTTP API
Makefile
pyproject.toml
```

## Configuration

`DATABASE_URL` is read from the environment. The Makefile constructs a sensible
local default (`postgresql://$USER@localhost:5432/loyalty`); override any of
`DB_NAME`, `DB_USER`, `DB_HOST`, `DB_PORT`, or `DATABASE_URL` to point
elsewhere.

---

## Design

### Data model

```
purchases
  customer_id    TEXT       -- opaque customer identifier
  transaction_id TEXT       -- idempotency key for earn / refund
  price          NUMERIC    -- original purchase price (drives tier)
  timestamp      TIMESTAMPTZ-- when the purchase happened (drives expiry)
  available      NUMERIC    -- points still redeemable from this purchase
  PRIMARY KEY (customer_id, transaction_id)

rewards
  reward_id      TEXT PRIMARY KEY
  display_name   TEXT
  points         NUMERIC
```

**Key choices:**

- **One row per purchase** — A earns points (1 pt per $1, hence the same
  `NUMERIC` for both `price` and `available`), expires as a unit at
  `timestamp + 365 days`, and can be partially refunded. We deliberately do
  not track item identity within a purchase — that's the upstream POS
  system's job — so a caller that issues two refund calls against the same
  underlying item will succeed in double-refunding it. Idempotency is
  per-`transaction_id`, not per-line-item.
- **`price` and `available` separately.** `price` is the record of what the
  customer spent and drives **tier**; `available` is the remaining
  redeemable balance and drives **points balance**. Redemptions only reduce
  `available`; refunds reduce both. Mutating `price` on refund is a
  simplification — it means tier is computed from net spend with no extra
  bookkeeping. The more faithful alternative is to keep `price` immutable
  and track refunds in a separate column, then subtract them at read time;
  that buys a cleaner audit trail at the cost of a bit of complexity
- **`NUMERIC` (→ `Decimal`)** rather than `float` so prices and points are
  exact — no floating-point drift in financial arithmetic.

### Trade-off: optimistic concurrency, not row locks

Both `redeem` and `refund` mutate `available` (and possibly `price`) on rows
that another concurrent request could be touching. One simple locking fix is
`SELECT ... FOR UPDATE`. Instead, every mutating `UPDATE` includes the
*previously observed* values of the columns it mutates in its `WHERE` clause:

```sql
UPDATE purchases
SET available = available - %(claimed)s
WHERE customer_id = %(customer_id)s
  AND transaction_id = %(transaction_id)s
  AND available = %(available)s   -- the value we just read
```

If the row changed under us, `rowcount == 0`, we raise an internal
`_ConflictError`, and `tenacity` retries the whole operation a bounded number
of times with random exponential backoff before surfacing a `409 Conflict`.

The trade-off: simple and lock-free, but pathologically contended workloads
(many concurrent redemptions on the same customer) could exhaust retries.
Since "contention" here is bounded to a customer, this is likely preferable --
it is unlikely a single customer is racing to redeem many rewards at once.

### Other notable decisions

- **Decorator-driven routing.** `@get` / `@post` decorators in
  `decorators.py` register handlers with a singleton `Router` and handle
  Pydantic parsing of path/query/body params. Handler functions are
  declarative — no boilerplate.
- **Redemption order = oldest first (FIFO).** `_get_purchases` returns
  purchases ordered by `timestamp ASC`, and `_claim` consumes them in that
  order. This intentionally drains points closest to expiry first.
- **Tier expiry projection.** `balance` returns `loyalty_tier_expiration` —
  the timestamp at which enough `price` will roll out of the 12-month window
  to drop the customer below their current tier. Computed by walking
  oldest-first and finding the tipping purchase.
- **No points debt.** Refunds can only consume `available` points on the
  refunded purchase — they never push a customer's balance negative. This
  means a customer can "cheat" the system by redeeming a reward and then
  refunding the underlying purchase: they keep the reward and pay nothing.
  Closing this hole requires either allowing negative balances (and chasing
  the customer for them later) or holding redemptions in an escrow state
  until the refund window closes; both add real complexity for what is
  ultimately a fraud-prevention concern better handled at the POS or
  payments layer.

### What I'd change with more time

- **Tests.** `scripts/smoke_test.py` exercises the full HTTP path with
  assertions, but a proper unit-test suite (especially around concurrency,
  where most of the complexity lives) would be the next thing to add.
- **Indexes.** A composite index on `purchases(customer_id, timestamp)` would
  matter once the table grows; primary key alone covers the current queries
  but not the ranged ones.
- **Real schema management.** Right now `scripts/init.py` is `CREATE TABLE IF NOT
  EXISTS`. A proper migration runner (or Alembic) would matter the moment
  the schema needs to change in production.
- **Observability.** Just `logging` today — request IDs, structured logs,
  and basic metrics on retries / conflict rates would all be cheap wins.

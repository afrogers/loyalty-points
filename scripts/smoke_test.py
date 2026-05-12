#!/usr/bin/env python3
"""
Smoke test: seeds rewards, exercises earn / redeem / refund across two
customers via the HTTP API, and demonstrates the 12-month points-expiry window.

Run with:  uv run python scripts/smoke_test.py
"""
import json
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.server import ThreadingHTTPServer

# Import handler module so its decorators register all routes before the server starts.
import loyalty.handler  # noqa: F401
from loyalty import data, sql_client
from loyalty.server import _Handler

# ── start server in a background thread ──────────────────────────────────────

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

PORT = _free_port()
BASE = f"http://127.0.0.1:{PORT}"

httpd = ThreadingHTTPServer(("127.0.0.1", PORT), _Handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()

# ── HTTP helpers ──────────────────────────────────────────────────────────────

def _req(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    url = BASE + path
    data_bytes = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data_bytes, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def get(path: str) -> tuple[int, dict]:
    return _req("GET", path)

def post(path: str, body: dict | None = None) -> tuple[int, dict]:
    return _req("POST", path, body or {})

def ts(dt: datetime) -> str:
    return dt.isoformat()

def uid() -> str:
    return str(uuid.uuid4())

def check(label: str, actual, expected) -> None:
    ok = Decimal(str(actual)) == Decimal(str(expected))
    mark = "✓" if ok else "✗ FAIL"
    print(f"    [{mark}] {label}: {actual} pts (expected {expected})")
    assert ok, f"{label}: got {actual}, expected {expected}"

def check_tier(label: str, body: dict, expected_tier: str | None, expected_expiry_approx: datetime | None = None) -> None:
    tier = body.get("loyalty_tier")
    ok = tier == expected_tier
    mark = "✓" if ok else "✗ FAIL"
    print(f"    [{mark}] {label} tier: {tier} (expected {expected_tier})")
    assert ok, f"{label} tier: got {tier!r}, expected {expected_tier!r}"
    if expected_expiry_approx is not None:
        expiry = datetime.fromisoformat(body["loyalty_tier_expiration"])
        diff = abs((expiry - expected_expiry_approx).total_seconds())
        ok2 = diff < 3600  # within 1 hour
        mark2 = "✓" if ok2 else "✗ FAIL"
        print(f"    [{mark2}] {label} tier expiry: {expiry.date()} (expected ~{expected_expiry_approx.date()})")
        assert ok2, f"{label} expiry off by {diff}s"

# ── initialise schema ─────────────────────────────────────────────────────────

conn = sql_client.connect()
data.initialize(conn)
conn.close()

NOW = datetime.now(tz=timezone.utc)

def ago(**kw) -> datetime:
    return NOW - timedelta(**kw)

def balance(customer_id: str, at: datetime | None = None) -> dict:
    path = f"/customers/{customer_id}/points"
    if at:
        path += "?timestamp=" + urllib.parse.quote(ts(at))
    status, body = get(path)
    assert status == 200, f"balance failed: {body}"
    return body

def pts(body: dict) -> Decimal:
    return Decimal(str(body["points"]))

# ════════════════════════════════════════════════════════════════════════════
# Rewards
# ════════════════════════════════════════════════════════════════════════════

COFFEE          = uid()
CINEMA_TICKET   = uid()
AMAZON_GIFTCARD = uid()

print("\n── Rewards ─────────────────────────────────────────────────────────────")
rewards = [
    {"reward_id": COFFEE,          "display_name": "Free Coffee",          "points": "50"},
    {"reward_id": CINEMA_TICKET,   "display_name": "Cinema Ticket",        "points": "100"},
    {"reward_id": AMAZON_GIFTCARD, "display_name": "$10 Amazon Gift Card", "points": "200"},
]
for r in rewards:
    status, body = post("/rewards", r)
    assert status == 200, f"add_reward failed: {body}"
    print(f"  + {r['display_name']:<28} ({r['points']} pts)")

status, body = get("/rewards")
assert status == 200
print(f"  Listed {len(body['rewards'])} rewards via GET /rewards")

# ════════════════════════════════════════════════════════════════════════════
# Alice
# ════════════════════════════════════════════════════════════════════════════

ALICE = uid()
print(f"\n── Alice ───────────────────────────────────────────────────────────────")

tx_a1 = uid()  # 15 months ago → outside 12-month window (expired)
tx_a2 = uid()  # 6 months ago  → valid
tx_a3 = uid()  # 1 month ago   → valid

for tx, price, when, label in [
    (tx_a1, "80",  ago(days=456), "15 mo ago, expired"),
    (tx_a2, "120", ago(days=180), "6 mo ago"),
    (tx_a3, "60",  ago(days=30),  "1 mo ago"),
]:
    status, body = post(f"/customers/{ALICE}/earn", {
        "transaction_id": tx, "price": price, "timestamp": ts(when),
    })
    assert status == 200, f"earn failed: {body}"
    print(f"  Earned ${price} ({label})")

print("  → 80 + 120 + 60 = 260 pts total, but 80 are outside the 12-month window")

b = balance(ALICE)
print(f"  Balance now: {pts(b)} pts")
check("Alice initial balance (expiry applied)", pts(b), Decimal("180"))
# price in window = 120 + 60 = 180 → silver (≥100); drops below 100 when $120 purchase expires
check_tier("Alice initial", b, "silver", ago(days=180) + timedelta(days=365))

# Redeem cinema ticket (100 pts)
status, body = post(f"/customers/{ALICE}/redeem/{CINEMA_TICKET}", {"timestamp": ts(NOW)})
assert status == 200, f"redeem failed: {body}"
b = balance(ALICE)
print(f"\n  Redeemed Cinema Ticket (-100 pts) → {pts(b)} pts")
check("Alice after cinema ticket", pts(b), Decimal("80"))
# price in window still 180 → still silver
check_tier("Alice after cinema ticket", b, "silver")

# Redeem coffee (50 pts)
status, body = post(f"/customers/{ALICE}/redeem/{COFFEE}", {"timestamp": ts(NOW)})
assert status == 200, f"redeem failed: {body}"
b = balance(ALICE)
print(f"  Redeemed Free Coffee    (-50 pts)  → {pts(b)} pts")
check("Alice after coffee", pts(b), Decimal("30"))
# price in window still 180 → still silver
check_tier("Alice after coffee", b, "silver")

# Attempt amazon gift card (200 pts) — should be rejected
print("\n  Attempting Amazon Gift Card (200 pts) with only 30 pts…")
status, body = post(f"/customers/{ALICE}/redeem/{AMAZON_GIFTCARD}", {"timestamp": ts(NOW)})
assert status == 400, f"expected 400, got {status}: {body}"
print(f"  ✓  Correctly rejected (HTTP {status}): {body['error']}")

# Expiry: querying with an old timestamp widens the window to include tx_a1
AT_11_MO_AGO = ago(days=335)
b_extended = balance(ALICE, at=AT_11_MO_AGO)
print(f"\n  Balance re-queried with timestamp 11 months ago (widens window): {pts(b_extended)} pts")

check("Alice balance with extended window", pts(b_extended), Decimal("110"))
# price in window = 80 + 120 + 60 = 260 → still silver
check_tier("Alice extended window", b_extended, "silver")

# ════════════════════════════════════════════════════════════════════════════
# Bob
# ════════════════════════════════════════════════════════════════════════════

BOB = uid()
print(f"\n── Bob ─────────────────────────────────────────────────────────────────")

tx_b1 = uid()  # 2 months ago
tx_b2 = uid()  # 10 days ago

for tx, price, when, label in [
    (tx_b1, "100", ago(days=60), "2 mo ago"),
    (tx_b2, "150", ago(days=10), "10 days ago"),
]:
    status, body = post(f"/customers/{BOB}/earn", {
        "transaction_id": tx, "price": price, "timestamp": ts(when),
    })
    assert status == 200, f"earn failed: {body}"
    print(f"  Earned ${price} ({label})")

b = balance(BOB)
print(f"  Balance: {pts(b)} pts")
check("Bob initial balance", pts(b), Decimal("250"))
# price in window = 100 + 150 = 250 → silver; drops below 100 when both expire; tipping point is tx_b2
check_tier("Bob initial", b, "silver", ago(days=10) + timedelta(days=365))

# Redeem amazon gift card (200 pts) — drains tx_b1 fully, then 100 from tx_b2
status, body = post(f"/customers/{BOB}/redeem/{AMAZON_GIFTCARD}", {"timestamp": ts(NOW)})
assert status == 200, f"redeem failed: {body}"
b = balance(BOB)
print(f"\n  Redeemed Amazon Gift Card (-200 pts) → {pts(b)} pts")
check("Bob after amazon gift card", pts(b), Decimal("50"))
# price in window still 250 → still silver
check_tier("Bob after redemption", b, "silver")

# Partial refund $30 on tx_b2 (price $150, available 50 → price $120, available 20)
status, body = post(f"/customers/{BOB}/refund/{tx_b2}", {
    "amount": "30", "timestamp": ts(NOW),
})
assert status == 200, f"refund failed: {body}"
b = balance(BOB)
print(f"  Refunded $30 on tx_b2 (price $150→$120, available 50→20 pts) → {pts(b)} pts")

# price in window = 100 + 120 = 220 → still silver
check_tier("Bob after refund", b, "silver")

print("\n── All checks passed ───────────────────────────────────────────────────\n")

httpd.shutdown()

"""CLI for the loyalty points service.

Subcommands map 1-to-1 to the HTTP handlers in handler.py.
The server URL defaults to http://127.0.0.1:8080 and can be overridden with
--url or the LOYALTY_URL environment variable.

Run with:  uv run points <command> [options]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Sequence

CommandFn = Callable[[argparse.Namespace], int | None]

DEFAULT_URL = os.environ.get("LOYALTY_URL", "http://127.0.0.1:8080")


@dataclass
class _Arg:
    flags: tuple[str, ...]
    kwargs: dict[str, Any]


def arg(*flags: str, **kwargs: Any) -> _Arg:
    return _Arg(flags=flags, kwargs=kwargs)


_COMMANDS: dict[str, tuple[CommandFn, str, list[_Arg]]] = {}


def command(name: str, help: str = "", args: Sequence[_Arg] = ()) -> Callable[[CommandFn], CommandFn]:
    def deco(fn: CommandFn) -> CommandFn:
        _COMMANDS[name] = (fn, help, list(args))
        return fn
    return deco


def _print(payload: Any) -> None:
    if isinstance(payload, str):
        print(payload)
    else:
        print(json.dumps(payload, indent=2, default=str))


# ── HTTP helpers ──────────────────────────────────────────────────────────────

def _req(base: str, method: str, path: str, body: dict | None = None, params: dict | None = None) -> Any:
    url = base.rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data_bytes = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data_bytes, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        payload = json.loads(e.read())
        print(f"error (HTTP {e.code}): {payload.get('error', payload)}", file=sys.stderr)
        sys.exit(1)


# ── Commands ──────────────────────────────────────────────────────────────────

@command(
    "rewards-add",
    help="Add (or update) a reward in the catalog",
    args=[
        arg("--reward-id",    required=True, dest="reward_id"),
        arg("--name",         required=True, dest="display_name"),
        arg("--points",       required=True, help="Points cost"),
    ],
)
def _rewards_add(ns: argparse.Namespace) -> None:
    result = _req(ns.url, "POST", "/rewards", {
        "reward_id": ns.reward_id,
        "display_name": ns.display_name,
        "points": ns.points,
    })
    _print(result)


@command(
    "rewards-list",
    help="List all available rewards",
    args=[],
)
def _rewards_list(ns: argparse.Namespace) -> None:
    result = _req(ns.url, "GET", "/rewards")
    _print(result)


@command(
    "earn",
    help="Record points earned from a purchase",
    args=[
        arg("--customer",     required=True, dest="customer_id"),
        arg("--tx-id",        required=True, dest="transaction_id", help="Purchase transaction UUID"),
        arg("--price",        required=True, help="Purchase price in dollars"),
        arg("--timestamp",    default=None,  help="ISO-8601 timestamp (default: now)"),
    ],
)
def _earn(ns: argparse.Namespace) -> None:
    body: dict[str, Any] = {"transaction_id": ns.transaction_id, "price": ns.price}
    if ns.timestamp:
        body["timestamp"] = ns.timestamp
    result = _req(ns.url, "POST", f"/customers/{ns.customer_id}/earn", body)
    _print(result)


@command(
    "redeem",
    help="Redeem points for a reward",
    args=[
        arg("--customer",     required=True, dest="customer_id"),
        arg("--reward-id",    required=True, dest="reward_id"),
        arg("--timestamp",    default=None,  help="ISO-8601 timestamp (default: now)"),
    ],
)
def _redeem(ns: argparse.Namespace) -> None:
    body: dict[str, Any] = {}
    if ns.timestamp:
        body["timestamp"] = ns.timestamp
    result = _req(ns.url, "POST", f"/customers/{ns.customer_id}/redeem/{ns.reward_id}", body)
    _print(result)


@command(
    "balance",
    help="Show a customer's current point balance",
    args=[
        arg("--customer",     required=True, dest="customer_id"),
        arg("--timestamp",    default=None,  help="ISO-8601 timestamp (default: now)"),
    ],
)
def _balance(ns: argparse.Namespace) -> None:
    params = {"timestamp": ns.timestamp} if ns.timestamp else None
    result = _req(ns.url, "GET", f"/customers/{ns.customer_id}/points", params=params)
    _print(result)


@command(
    "refund",
    help="Refund a purchase amount and restore available points",
    args=[
        arg("--customer",     required=True, dest="customer_id"),
        arg("--tx-id",        required=True, dest="transaction_id", help="Purchase transaction UUID"),
        arg("--amount",       required=True, help="Refund amount in dollars"),
        arg("--timestamp",    default=None,  help="ISO-8601 timestamp (default: now)"),
    ],
)
def _refund(ns: argparse.Namespace) -> None:
    body: dict[str, Any] = {"amount": ns.amount}
    if ns.timestamp:
        body["timestamp"] = ns.timestamp
    result = _req(ns.url, "POST", f"/customers/{ns.customer_id}/refund/{ns.transaction_id}", body)
    _print(result)


# ── Entry point ───────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="points", description="Loyalty points CLI")
    parser.add_argument("--url", default=DEFAULT_URL, help="Server base URL (or set LOYALTY_URL)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, (_fn, help_text, cmd_args) in _COMMANDS.items():
        sp = sub.add_parser(name, help=help_text)
        for a in cmd_args:
            sp.add_argument(*a.flags, **a.kwargs)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    ns = _build_parser().parse_args(argv)
    fn, _, _ = _COMMANDS[ns.cmd]
    try:
        return fn(ns) or 0
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

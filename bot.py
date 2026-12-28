"""Live runner for Garuda Week Ledger on predicted.gg (paper only).

Usage:
    CT_API_KEY_FILE=/path/to/key.txt COMMIT8=<commit8> python3 bot.py --status
    CT_API_KEY_FILE=/path/to/key.txt COMMIT8=<commit8> python3 bot.py --dry-run
    CT_API_KEY_FILE=/path/to/key.txt COMMIT8=<commit8> python3 bot.py --once
    CT_API_KEY_FILE=/path/to/key.txt COMMIT8=<commit8> python3 bot.py --flatten

Every race order is tagged client_order_id mf1.<commit8>.<n> with a
monotonic counter persisted outside the repository, so a restarted
operator never reuses an id and the race's tagging gate stays clean.
The API key is read from the environment or a file outside the repo and
is never printed or committed.  No real money moves: predicted.gg is a
paper-trading venue and this bot only ever trades US stocks/ETFs there.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

from strategy import BASKET, Book, Order, Position, decide, trend_regime

VENUE = os.environ.get("PREDICTED_API_URL", "https://predicted.gg")
STATE_PATH = Path(os.environ.get(
    "GARUDA_STATE", str(Path.home() / ".garuda-week-ledger-state.json")))


def load_key() -> str:
    key = os.environ.get("CT_API_KEY", "").strip()
    if key:
        return key
    key_file = os.environ.get("CT_API_KEY_FILE", "")
    if key_file:
        return Path(key_file).read_text().strip()
    raise SystemExit("set CT_API_KEY or CT_API_KEY_FILE (outside the repo)")


class Venue:
    """Minimal predicted.gg HTTP client (stdlib only)."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            VENUE + path, data=data, method=method,
            headers={
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (garuda-week-ledger)",
            })
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())

    def account(self) -> dict:
        return self.call("GET", "/v1/account")

    def positions(self) -> list[dict]:
        result = self.call("GET", "/v1/positions")
        if isinstance(result, dict):
            return result.get("positions") or result.get("items") or []
        return result

    def place(self, order: Order, client_order_id: str) -> dict:
        body = {
            "client_order_id": client_order_id,
            "symbol": order.symbol,
            "asset_class": "stock",
            "side": order.side,
            "qty": format_qty(order.qty),
            "type": "market",
            "time_in_force": "gtc",
        }
        return self.call("POST", "/v1/orders", body)


def format_qty(qty: float) -> str:
    """Decimal-string quantity, trimmed, never scientific notation."""
    text = f"{qty:.6f}".rstrip("0").rstrip(".")
    return text if text else "0"


class Tagger:
    """Monotonic mf1.<commit8>.<n> counter persisted across restarts."""

    def __init__(self, commit8: str) -> None:
        if len(commit8) != 8:
            raise SystemExit("COMMIT8 must be the first 8 chars of the entry commit")
        self.commit8 = commit8
        self.state = {"counter": 0, "profit_locked_day": ""}
        if STATE_PATH.exists():
            self.state.update(json.loads(STATE_PATH.read_text()))

    def next_id(self) -> str:
        self.state["counter"] = int(self.state.get("counter", 0)) + 1
        self.save()
        return f"mf1.{self.commit8}.{self.state['counter']}"

    def save(self) -> None:
        STATE_PATH.write_text(json.dumps(self.state, indent=2))


def fetch_closes(symbol: str, range_: str = "6mo") -> list[float]:
    """Daily closes from Yahoo's public chart endpoint (quotes only)."""
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?range={range_}&interval=1d")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read())
    result = payload["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    return [float(c) for c in closes if c]


def fetch_price(symbol: str) -> float:
    """Latest regular-market price for one symbol."""
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?range=5d&interval=1d")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read())
    meta = payload["chart"]["result"][0]["meta"]
    return float(meta["regularMarketPrice"])


def current_book(venue: Venue, split_start_equity: float) -> Book:
    account = venue.account()
    book = Book(
        equity=float(account["equity"]),
        cash=float(account["cash"]),
        split_start_equity=split_start_equity,
    )
    for row in venue.positions():
        qty = float(row.get("qty", 0))
        if qty:
            symbol = row["symbol"]
            book.positions[symbol] = Position(
                symbol=symbol,
                qty=abs(qty),
                avg_cost=float(row.get("avg_cost") or row.get("avg_entry_price") or 0),
            )
    return book


def describe(book: Book, prices: dict[str, float]) -> str:
    lines = [
        f"equity ${book.equity:,.2f}  cash ${book.cash:,.2f}  "
        f"gross {book.gross_fraction(prices):.1%}  "
        f"day {book.day_return():+.3%}  week {book.week_return():+.3%}"
    ]
    for symbol in sorted(book.positions):
        pos = book.positions[symbol]
        price = prices.get(symbol, pos.avg_cost)
        lines.append(
            f"  {symbol:6s} qty {pos.qty:12.6f} avg ${pos.avg_cost:,.2f} "
            f"mark ${price:,.2f} mv ${pos.market_value(price):,.2f}")
    if not book.positions:
        lines.append("  (flat)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true", help="print book, trade nothing")
    group.add_argument("--dry-run", action="store_true", help="print planned orders only")
    group.add_argument("--once", action="store_true", help="one decide + execute pass")
    group.add_argument("--flatten", action="store_true", help="sell every position")
    parser.add_argument("--split-start-equity", type=float, default=100_000.0,
                        help="equity at the current split's open")
    args = parser.parse_args(argv)

    venue = Venue(load_key())
    prices = {symbol: fetch_price(symbol) for symbol in BASKET}
    book = current_book(venue, args.split_start_equity)
    print(describe(book, prices))

    if args.status:
        return 0

    if args.flatten:
        orders = [Order(symbol, "sell", book.positions[symbol].qty, "operator flatten")
                  for symbol in sorted(book.positions)]
    else:
        spy_closes = fetch_closes("SPY")
        regime = trend_regime(spy_closes)
        print(f"regime: {regime} (SPY last close {spy_closes[-1]:,.2f})")
        tagger_state = {}
        if STATE_PATH.exists():
            tagger_state = json.loads(STATE_PATH.read_text())
        today = os.environ.get("GARUDA_TODAY", "")
        locked = bool(today) and tagger_state.get("profit_locked_day") == today
        orders = decide(book, prices, spy_closes, profit_locked_today=locked)

    if not orders:
        print("no orders")
        return 0

    for order in orders:
        print(f"plan {order.side:4s} {order.symbol:6s} qty {format_qty(order.qty):>12s} "
              f"~${order.notional(prices.get(order.symbol, 0)):,.2f}  {order.reason}")

    if args.dry_run:
        print("dry run: nothing placed")
        return 0

    tagger = Tagger(os.environ.get("COMMIT8", ""))
    for order in orders:
        client_id = tagger.next_id()
        try:
            answer = venue.place(order, client_id)
            placed = answer.get("order", answer)
            print(f"placed {client_id} {order.side} {order.symbol} "
                  f"status={placed.get('status')} filled={placed.get('filled_qty')}")
            if order.reason == "profit lock trim":
                tagger.state["profit_locked_day"] = os.environ.get("GARUDA_TODAY", "")
                tagger.save()
        except Exception as exc:  # venue refusals carry the reason; keep going
            print(f"refused {client_id} {order.side} {order.symbol}: {exc}",
                  file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

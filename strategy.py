"""Garuda Week Ledger: variance-first US equities strategy for one NYSE week.

The race is scored by annualized MPPM with gamma = 10 over five daily
splits.  That objective punishes variance far harder than it rewards raw
return, so this module is built around three ideas:

1. Cash is the ballast.  Only a trend-dependent fraction of equity is ever
   deployed; the rest sits in cash and cannot produce a bad split.
2. The deployed slice is a diversified basket (broad ETFs plus liquid
   mega-caps), never a single-name lottery ticket.
3. Each trading day has a hard loss budget.  Breaching it flattens the
   book and stands the bot down for the rest of that split, because one
   deep red day costs more MPPM than several small green days earn.

Everything here is pure: no network, no clock, no randomness.  The live
runner in bot.py feeds it quotes and positions and executes its orders.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

# Basket weights are shares of the *deployed* slice, not of equity.
# ETFs carry most of the weight; single names are capped small so an
# earnings-style gap in one name cannot dominate a daily split.
BASKET: dict[str, float] = {
    "SPY": 0.30,
    "QQQ": 0.20,
    "DIA": 0.10,
    "IWM": 0.05,
    "AAPL": 0.08,
    "MSFT": 0.08,
    "AMZN": 0.07,
    "GOOGL": 0.06,
    "JPM": 0.06,
}

# Gross exposure (fraction of equity) by trend regime.  Even in the best
# regime 60% stays in cash: with gamma = 10 the variance-optimal
# deployment for a ~1.3% daily-vol basket is well under half of equity.
GROSS_TREND_UP = 0.40
GROSS_NEUTRAL = 0.20
GROSS_TREND_DOWN = 0.0

# A single order may not exceed this fraction of equity (the venue caps
# opening orders at 25%; staying under 15% also keeps volume-cap
# rejections rare on the ETF legs).
MAX_ORDER_FRACTION = 0.15

# Daily split protection.  If equity falls this far below the split's
# opening equity, flatten everything and do not re-enter that day.
DAILY_LOSS_BUDGET = 0.0035

# Whole-week protection: if cumulative equity falls this far below the
# starting cash, flatten and stand down for the rest of the race.  A
# small locked-in loss still beats gambling to recover under gamma = 10.
WEEK_LOSS_BUDGET = 0.008

# Profit lock: once a day is up this much, trim half the book so the
# split stays green even if the afternoon reverses.
DAILY_PROFIT_LOCK = 0.0045
PROFIT_LOCK_TRIM = 0.5

# Do not churn: only trade a leg when its dollar distance from target
# exceeds both a relative band and a minimum ticket.  Every round trip
# pays the venue fee twice, so noise trades are pure drag.
REBALANCE_BAND = 0.25
MIN_TICKET_USD = 250.0

FEE_RATE = 0.001  # 10 bps per fill side on the venue


@dataclass
class Position:
    symbol: str
    qty: float
    avg_cost: float

    def market_value(self, price: float) -> float:
        return self.qty * price


@dataclass
class Book:
    equity: float
    cash: float
    split_start_equity: float
    week_start_equity: float = 100_000.0
    positions: dict[str, Position] = field(default_factory=dict)

    def gross_fraction(self, prices: dict[str, float]) -> float:
        if self.equity <= 0:
            return 0.0
        invested = sum(
            pos.market_value(prices.get(sym, pos.avg_cost))
            for sym, pos in self.positions.items()
        )
        return invested / self.equity

    def day_return(self) -> float:
        if self.split_start_equity <= 0:
            return 0.0
        return self.equity / self.split_start_equity - 1.0

    def week_return(self) -> float:
        if self.week_start_equity <= 0:
            return 0.0
        return self.equity / self.week_start_equity - 1.0


@dataclass
class Order:
    symbol: str
    side: str  # "buy" or "sell"
    qty: float
    reason: str

    def notional(self, price: float) -> float:
        return self.qty * price


def ema(values: list[float], span: int) -> float:
    """Exponential moving average with the standard 2/(span+1) weight."""
    if not values:
        raise ValueError("ema needs at least one value")
    weight = 2.0 / (span + 1)
    result = values[0]
    for value in values[1:]:
        result = value * weight + result * (1.0 - weight)
    return result


def momentum(values: list[float], lookback: int) -> float:
    """Fractional change over the last `lookback` steps."""
    if len(values) <= lookback or values[-1 - lookback] <= 0:
        return 0.0
    return values[-1] / values[-1 - lookback] - 1.0


def realised_vol(values: list[float], lookback: int = 20) -> float:
    """Daily log-return volatility over the recent window."""
    window = values[-(lookback + 1):]
    if len(window) < 3:
        return 0.0
    rets = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var)


def trend_regime(spy_closes: list[float]) -> str:
    """Classify the market from SPY history: 'up', 'neutral' or 'down'.

    Both signals must agree for the aggressive regime.  Price above its
    20-day EMA with positive 5-day momentum is 'up'; price below the EMA
    with negative momentum is 'down'; anything mixed is 'neutral'.
    """
    if len(spy_closes) < 25:
        return "neutral"
    price = spy_closes[-1]
    trend_line = ema(spy_closes, 20)
    mom5 = momentum(spy_closes, 5)
    if price > trend_line and mom5 > 0:
        return "up"
    if price < trend_line and mom5 < 0:
        return "down"
    return "neutral"


def target_gross(regime: str, spy_closes: list[float]) -> float:
    """Gross exposure for the regime, scaled down when vol is elevated.

    The base gross assumes roughly 1% daily SPY volatility.  When recent
    realised vol runs hotter, deployment shrinks in inverse proportion,
    because MPPM's variance penalty grows with the square of exposure.
    """
    base = {
        "up": GROSS_TREND_UP,
        "neutral": GROSS_NEUTRAL,
        "down": GROSS_TREND_DOWN,
    }[regime]
    if base <= 0:
        return 0.0
    vol = realised_vol(spy_closes, 20)
    if vol > 0.01:
        base *= 0.01 / vol
    return max(0.0, min(base, GROSS_TREND_UP))


def mppm(daily_returns: list[float], gamma: float = 10.0,
         periods_per_year: int = 252) -> float:
    """Manipulation-proof performance measure, annualised.

    Mirrors the race scorer: the certainty-equivalent daily return under
    power utility with risk aversion `gamma`, scaled to a year.  A ruin
    split (return <= -100%) returns the all-loss floor.
    """
    if not daily_returns:
        return 0.0
    if any(1.0 + r <= 0 for r in daily_returns):
        return -100.0
    mean_power = sum((1.0 + r) ** (-gamma) for r in daily_returns)
    mean_power /= len(daily_returns)
    daily_ce = mean_power ** (-1.0 / gamma) - 1.0
    return daily_ce * periods_per_year


def _flatten_orders(book: Book, reason: str) -> list[Order]:
    orders = []
    for symbol in sorted(book.positions):
        qty = book.positions[symbol].qty
        if qty > 0:
            orders.append(Order(symbol, "sell", qty, reason))
    return orders


def decide(book: Book, prices: dict[str, float],
           spy_closes: list[float],
           profit_locked_today: bool = False) -> list[Order]:
    """Return the orders to place now.  Pure and deterministic.

    Order of checks matters: week budget first, then the daily budget,
    then the profit lock, then ordinary rebalancing toward the target
    basket.  Sells are emitted before buys so cash is freed first.
    """
    if book.equity <= 0:
        return []

    if book.week_return() <= -WEEK_LOSS_BUDGET and book.positions:
        return _flatten_orders(book, "week loss budget breached")

    if book.day_return() <= -DAILY_LOSS_BUDGET and book.positions:
        return _flatten_orders(book, "daily loss budget breached")

    regime = trend_regime(spy_closes)
    gross = target_gross(regime, spy_closes)

    if (not profit_locked_today and book.positions
            and book.day_return() >= DAILY_PROFIT_LOCK):
        # Trim every leg by the same fraction: the split is locked
        # green while half the upside participation remains.
        orders = []
        for symbol in sorted(book.positions):
            qty = book.positions[symbol].qty * PROFIT_LOCK_TRIM
            price = prices.get(symbol, 0.0)
            if qty > 0 and qty * price >= MIN_TICKET_USD:
                orders.append(Order(symbol, "sell", qty, "profit lock trim"))
        if orders:
            return orders

    target_dollars = {
        symbol: book.equity * gross * weight
        for symbol, weight in BASKET.items()
    }

    sells: list[Order] = []
    buys: list[Order] = []
    max_order = book.equity * MAX_ORDER_FRACTION

    for symbol in sorted(BASKET):
        price = prices.get(symbol, 0.0)
        if price <= 0:
            continue
        held = book.positions[symbol].qty if symbol in book.positions else 0.0
        held_dollars = held * price
        target = target_dollars[symbol]
        delta = target - held_dollars

        # Inside the band (or below the minimum ticket) do nothing:
        # fees would eat more than the correction is worth.
        band = max(REBALANCE_BAND * target, MIN_TICKET_USD)
        if abs(delta) <= band and held > 0:
            continue
        if abs(delta) < MIN_TICKET_USD:
            continue

        if delta < 0:
            qty = min(held, -delta / price)
            if qty > 0:
                sells.append(Order(symbol, "sell", qty,
                                   f"trim to {regime} target"))
        else:
            spend = min(delta, max_order, max(book.cash, 0.0))
            if spend >= MIN_TICKET_USD:
                buys.append(Order(symbol, "buy", spend / price,
                                  f"build {regime} basket"))

    # Any held symbol outside the basket is sold in full: asset-class
    # purity and a clean book matter more than a stray position.
    for symbol in sorted(book.positions):
        if symbol not in BASKET and book.positions[symbol].qty > 0:
            sells.append(Order(symbol, "sell",
                               book.positions[symbol].qty,
                               "non-basket position"))

    return sells + buys


def expected_fee_drag(orders: list[Order], prices: dict[str, float]) -> float:
    """Total venue fees these orders would pay if fully filled."""
    return sum(o.notional(prices.get(o.symbol, 0.0)) for o in orders) * FEE_RATE

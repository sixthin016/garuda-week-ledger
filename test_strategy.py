"""Unit tests for the Garuda Week Ledger strategy and bind nonce.

Run: python3 -m unittest test_strategy -v
"""

from __future__ import annotations

import math
import unittest

from bind import bind_nonce
from strategy import (
    BASKET,
    Book,
    Position,
    decide,
    ema,
    momentum,
    mppm,
    realised_vol,
    target_gross,
    trend_regime,
)

PRICES = {
    "SPY": 730.0, "QQQ": 678.0, "DIA": 497.0, "IWM": 268.0,
    "AAPL": 342.0, "MSFT": 459.0, "AMZN": 270.0, "GOOGL": 290.0,
    "JPM": 306.0,
}


def rising_closes(days: int = 60, start: float = 650.0,
                  daily: float = 0.002) -> list[float]:
    return [start * (1.0 + daily) ** i for i in range(days)]


def falling_closes(days: int = 60, start: float = 780.0,
                   daily: float = -0.003) -> list[float]:
    return [start * (1.0 + daily) ** i for i in range(days)]


def flat_book(equity: float = 100_000.0) -> Book:
    return Book(equity=equity, cash=equity, split_start_equity=equity)


def invested_book(equity: float = 100_000.0, gross: float = 0.30) -> Book:
    book = Book(equity=equity, cash=equity * (1 - gross),
                split_start_equity=equity)
    for symbol, weight in BASKET.items():
        dollars = equity * gross * weight
        book.positions[symbol] = Position(
            symbol, dollars / PRICES[symbol], PRICES[symbol])
    return book


class TestIndicators(unittest.TestCase):
    def test_ema_of_constant_series(self):
        self.assertAlmostEqual(ema([10.0] * 30, 20), 10.0)

    def test_ema_tracks_rising_series_below_price(self):
        closes = rising_closes()
        self.assertLess(ema(closes, 20), closes[-1])

    def test_momentum_sign(self):
        self.assertGreater(momentum(rising_closes(), 5), 0)
        self.assertLess(momentum(falling_closes(), 5), 0)

    def test_realised_vol_positive(self):
        closes = [100.0 * (1.01 if i % 2 else 0.99) ** 1 for i in range(30)]
        closes = [100.0]
        for i in range(29):
            closes.append(closes[-1] * (1.01 if i % 2 else 0.99))
        self.assertGreater(realised_vol(closes), 0.005)


class TestRegimeAndSizing(unittest.TestCase):
    def test_up_regime(self):
        self.assertEqual(trend_regime(rising_closes()), "up")

    def test_down_regime(self):
        self.assertEqual(trend_regime(falling_closes()), "down")

    def test_short_history_is_neutral(self):
        self.assertEqual(trend_regime([100.0, 101.0]), "neutral")

    def test_down_regime_deploys_nothing(self):
        self.assertEqual(target_gross("down", falling_closes()), 0.0)

    def test_up_gross_capped(self):
        gross = target_gross("up", rising_closes())
        self.assertGreater(gross, 0.0)
        self.assertLessEqual(gross, 0.40)

    def test_high_vol_shrinks_gross(self):
        calm = rising_closes(daily=0.001)
        wild = [650.0]
        for i in range(59):
            wild.append(wild[-1] * (1.025 if i % 2 else 0.982))
        self.assertLess(target_gross("up", wild), target_gross("up", calm))


class TestMppm(unittest.TestCase):
    def test_cash_par_is_zero(self):
        self.assertAlmostEqual(mppm([0.0] * 5), 0.0)

    def test_steady_gains_beat_cash(self):
        self.assertGreater(mppm([0.001] * 5), 0.0)

    def test_variance_is_punished(self):
        steady = mppm([0.001] * 5)
        wild = mppm([0.011, -0.009, 0.011, -0.009, 0.001])
        self.assertLess(wild, steady)

    def test_one_bad_day_hurts_more_than_it_earns_back(self):
        # +0.2% four days, -0.8% once: mean zero, MPPM deeply negative.
        self.assertLess(mppm([0.002, 0.002, 0.002, 0.002, -0.008]), 0.0)

    def test_ruin_floor(self):
        self.assertEqual(mppm([0.01, -1.0]), -100.0)


class TestDecide(unittest.TestCase):
    def test_flat_book_builds_basket_in_uptrend(self):
        orders = decide(flat_book(), PRICES, rising_closes())
        buys = [o for o in orders if o.side == "buy"]
        self.assertEqual(len(buys), len(BASKET))
        total = sum(o.notional(PRICES[o.symbol]) for o in buys)
        self.assertLessEqual(total, 0.40 * 100_000 + 1)
        self.assertGreater(total, 0.15 * 100_000)

    def test_no_buys_in_downtrend(self):
        orders = decide(flat_book(), PRICES, falling_closes())
        self.assertEqual([o for o in orders if o.side == "buy"], [])

    def test_daily_loss_budget_flattens(self):
        book = invested_book()
        book.equity = 99_600.0  # -0.40% on the split
        book.cash = 70_000.0
        orders = decide(book, PRICES, rising_closes())
        self.assertTrue(orders)
        self.assertTrue(all(o.side == "sell" for o in orders))
        self.assertEqual(len(orders), len(BASKET))

    def test_week_loss_budget_flattens(self):
        book = invested_book(equity=99_100.0)
        book.split_start_equity = 99_100.0  # flat today, -0.9% on week
        orders = decide(book, PRICES, rising_closes())
        self.assertTrue(all(o.side == "sell" for o in orders))

    def test_profit_lock_trims_half(self):
        book = invested_book()
        book.equity = 100_600.0  # +0.60% today
        book.split_start_equity = 100_000.0
        orders = decide(book, PRICES, rising_closes())
        self.assertTrue(orders)
        self.assertTrue(all(o.side == "sell" for o in orders))
        self.assertTrue(all("profit lock" in o.reason for o in orders))

    def test_profit_lock_only_once(self):
        book = invested_book()
        book.equity = 100_600.0
        orders = decide(book, PRICES, rising_closes(),
                        profit_locked_today=True)
        self.assertFalse(any("profit lock" in o.reason for o in orders))

    def test_non_basket_position_is_sold(self):
        book = flat_book()
        book.positions["NVDA"] = Position("NVDA", 10.0, 140.0)
        orders = decide(book, {**PRICES, "NVDA": 141.0}, falling_closes())
        self.assertTrue(any(o.symbol == "NVDA" and o.side == "sell"
                            for o in orders))

    def test_sells_come_before_buys(self):
        book = invested_book(gross=0.05)
        book.positions["SPY"] = Position("SPY", 100.0, PRICES["SPY"])
        orders = decide(book, PRICES, rising_closes())
        sides = [o.side for o in orders]
        if "sell" in sides and "buy" in sides:
            self.assertLess(max(i for i, s in enumerate(sides) if s == "sell"),
                            min(i for i, s in enumerate(sides) if s == "buy"))

    def test_basket_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(BASKET.values()), 1.0)


class TestBindNonce(unittest.TestCase):
    def test_nonce_shape(self):
        nonce = bind_nonce("predicted-stocks-week-01", "acct-1", "agt_1")
        self.assertTrue(nonce.startswith("mf1:"))
        self.assertEqual(len(nonce), 44)
        self.assertEqual(nonce, nonce.lower())

    def test_nonce_is_deterministic_and_specific(self):
        a = bind_nonce("slug-a", "acct", "agt")
        self.assertEqual(a, bind_nonce("slug-a", "acct", "agt"))
        self.assertNotEqual(a, bind_nonce("slug-b", "acct", "agt"))
        self.assertNotEqual(a, bind_nonce("slug-a", "acct", "agt2"))


if __name__ == "__main__":
    unittest.main()

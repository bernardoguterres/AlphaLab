"""Tests for PerformanceMetrics calculator."""

import json
import math

import numpy as np
import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.backtest.metrics import PerformanceMetrics


def _make_equity_curve(n=252, start_val=10_000, annual_return=0.10, seed=42):
    """Generate a synthetic equity curve."""
    rng = np.random.RandomState(seed)
    daily_ret = annual_return / 252
    daily_vol = 0.01
    returns = rng.normal(daily_ret, daily_vol, n)
    values = [start_val]
    for r in returns:
        values.append(values[-1] * (1 + r))
    dates = pd.bdate_range("2023-01-01", periods=n + 1)
    return [
        {"date": str(d.date()), "value": round(v, 2)} for d, v in zip(dates, values)
    ]


class TestPerformanceMetrics:
    def test_period_returns_follow_local_calendar_and_chronological_close(self):
        dates = pd.to_datetime(
            [
                "2024-11-01 03:15",
                "2024-11-01 03:45",
                "2024-11-03 04:45",
                "2024-11-03 05:15",
            ],
            utc=True,
        ).tz_convert("America/Havana")
        # The first two bars are in local October. The last two are 00:45
        # followed by 00:15 on the day the clock rolls back.
        curve = [
            {"date": date, "value": value}
            for date, value in zip(dates, [100, 110, 120, 121])
        ]

        returns = PerformanceMetrics().calculate_all(curve, [])["returns"]

        assert returns["monthly_returns"] == [10.0, 10.0]
        assert returns["yearly_returns"] == [21.0]

    def test_empty_curve(self):
        m = PerformanceMetrics()
        result = m.calculate_all([], [])
        assert result["returns"] == {}
        assert result["trades"]["total_trades"] == 0


def _assert_no_nan_or_inf(obj, path="result"):
    """Recursively assert no float in `obj` is NaN or +/-Infinity - both
    are invalid JSON per RFC 8259 and throw on strict client-side
    JSON.parse, even though Python's json module emits them by default."""
    if isinstance(obj, float):
        assert not math.isnan(obj), f"{path} is NaN"
        assert not math.isinf(obj), f"{path} is Infinity"
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_nan_or_inf(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _assert_no_nan_or_inf(v, f"{path}[{i}]")


class TestNaNInfinitySanitization:
    """Regression tests for audit bug 3.5: thin/early-backtest equity
    curves produced NaN for mean_daily_return/skewness/etc. (too few return
    observations), and an all-winning-trade backtest produced
    profit_factor=Infinity with no cap anywhere in the Flask path (one of
    two standalone export scripts capped it at 999, the other didn't -
    inconsistent). calculate_all() now sanitizes its entire return value at
    the boundary: NaN -> None, +/-Infinity -> +/-999.0.
    """

    def test_all_winning_trades_caps_profit_factor_instead_of_infinity(self):
        """Zero gross loss (every trade a winner) previously produced
        profit_factor=Infinity."""
        m = PerformanceMetrics()
        trades = [
            {
                "side": "buy",
                "status": "filled",
                "filled_price": 100,
                "shares": 10,
                "commission": 0,
            },
            {
                "side": "sell",
                "status": "filled",
                "filled_price": 110,
                "shares": 10,
                "commission": 0,
            },
        ]
        result = m.calculate_all(_make_equity_curve(), trades)
        assert result["trades"]["profit_factor"] == 999.0
        assert not math.isinf(result["trades"]["profit_factor"])

    def test_single_bar_equity_curve_fully_sanitized(self):
        """A single-bar curve (0 return observations - the most extreme
        thin-curve case) must not leak NaN anywhere in the response."""
        m = PerformanceMetrics()
        curve = [{"date": "2024-01-01", "value": 10_000.0}]
        result = m.calculate_all(curve, [])
        _assert_no_nan_or_inf(result, "result")


class TestMultiTickerAndTerminalTradeMetrics:
    """Tests for multi-ticker round trip isolation and terminal open position accounting."""

    def test_calculate_all_with_open_trades_and_terminal_prices(self):
        """calculate_all forwards include_open_trades and terminal_prices to trade metrics."""
        m = PerformanceMetrics()
        trades = [
            {
                "ticker": "AAPL",
                "side": "buy",
                "status": "filled",
                "shares": 10,
                "filled_price": 100.0,
                "commission": 1.0,
            },
            {
                "ticker": "MSFT",
                "side": "buy",
                "status": "filled",
                "shares": 10,
                "filled_price": 300.0,
                "commission": 1.0,
            },
            {
                "ticker": "MSFT",
                "side": "sell",
                "status": "filled",
                "shares": 10,
                "filled_price": 320.0,
                "commission": 1.0,
            },
        ]
        curve = _make_equity_curve()
        res_default = m.calculate_all(curve, trades)
        assert res_default["trades"]["total_trades"] == 1
        assert res_default["trades"]["win_rate"] == 1.0

        res_open = m.calculate_all(
            curve,
            trades,
            include_open_trades=True,
            terminal_prices={"AAPL": 125.0},
        )
        assert res_open["trades"]["total_trades"] == 2
        assert res_open["trades"]["win_rate"] == 1.0
        assert res_open["trades"]["best_trade"] == pytest.approx(249.0)

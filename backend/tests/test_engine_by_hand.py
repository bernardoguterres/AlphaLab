"""Whole simulations over a few made-up bars, with every number worked out by hand."""

import pandas as pd
import pytest

from alphalab.backtest.engine import BacktestEngine
from alphalab.strategies.base_strategy import BaseStrategy


class _Script(BaseStrategy):
    """Gives the signals of a script: {bar number: 1 or -1}."""

    name = "script"
    script: dict = {}

    def validate_params(self):
        pass

    def required_columns(self):
        return ["Close"]

    def generate_signals(self, data):
        signals = self._init_signals_frame(data)
        for bar, value in self.script.items():
            signals.iloc[bar, signals.columns.get_loc("signal")] = value
        return signals


def _bars(rows, atr=5.0):
    """rows: (open, high, low, close), filled up with the last close."""
    last = rows[-1][3]
    rows = rows + [(last, last, last, last)] * (12 - len(rows))
    df = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], dtype=float)
    df.index = pd.bdate_range("2024-01-02", periods=len(df))
    df["Volume"] = 1e6
    df["ATR"] = atr
    df.attrs["ticker"] = "X"
    return df


def _run(rows, script, sizing="equal_weight", costs=(0.0, 0.0), **risk):
    strategy = _Script({})
    strategy.script = script
    engine = BacktestEngine()
    engine.slippage, engine.commission = costs
    settings = {
        "stop_loss_pct": 90.0,
        "take_profit_pct": 900.0,
        "max_position_size_pct": 50.0,
        "trailing_stop_enabled": False,
        "trailing_stop_pct": 10.0,
        "commission_per_trade": 0.0,
    }
    return engine.run_backtest(
        strategy,
        _bars(rows),
        initial_capital=10_000.0,
        position_sizing=sizing,
        drawdown_halt_enabled=False,
        risk_settings=settings | risk,
    )


def _fills(results):
    return [
        (
            t["side"],
            t["shares"],
            round(t["filled_price"], 2),
            t["filled_timestamp"][:10],
        )
        for t in results.trades
        if t["status"] == "filled"
    ]


FLAT = (100, 100, 100, 100)


def test_trailing_stop_follows_the_highs_of_earlier_bars():
    rows = [FLAT, FLAT, FLAT, (100, 120, 100, 118), (118, 118, 109, 115)]
    rows += [(114, 115, 107, 112)]  # through 120 less 10% = 108
    fills = _fills(_run(rows, {1: 1}, trailing_stop_enabled=True))
    assert fills == [
        ("buy", 50, 100.0, "2024-01-04"),
        ("sell", 50, 108.0, "2024-01-09"),
    ]


def test_trailing_stop_does_not_use_the_high_of_the_same_bar():
    """Which came first, the high or the low, is unknown inside a bar."""
    rows = [FLAT, FLAT, FLAT, (100, 130, 110, 120), (120, 121, 118, 119)]
    fills = _fills(_run(rows, {1: 1}, trailing_stop_enabled=True))
    assert [f[0] for f in fills] == ["buy"]


@pytest.mark.parametrize("sizing", ["equal_weight", "volatility_weighted"])
def test_second_buy_only_fills_up_to_the_position_limit(sizing):
    """50% of 10,000 buys 50 at 100 (by risk: 2% of 10,000 / 10 = 20). At 80
    the account has 9,000 and may hold 4,500, of which 4,000 are there: 6 more.
    By risk: 9,600, of which 1,600 are held; 192 / 10 = 19."""
    rows = [FLAT, FLAT, FLAT, (80, 80, 80, 80)]
    fills = _fills(_run(rows, {1: 1, 4: 1}, sizing=sizing))
    first, second = (50, 6) if sizing == "equal_weight" else (20, 19)
    assert fills == [
        ("buy", first, 100.0, "2024-01-04"),
        ("buy", second, 80.0, "2024-01-09"),
    ]


def test_size_by_risk_is_limited_by_what_is_held():
    """2% of 9,000 at risk / 10 = 18 shares, but only 6 fit under the limit."""
    rows = [FLAT, FLAT, FLAT, (80, 80, 80, 80)]
    results = _run(
        rows, {1: 1, 4: 1}, sizing="volatility_weighted", max_position_size_pct=20.0
    )
    # 20 shares at 100; at 80: 9,600 x 20% = 1,920, of which 1,600 are held.
    assert [f[1] for f in _fills(results)] == [20, 4]


def test_benchmark_buys_whole_shares_at_the_first_open_with_all_costs():
    """Slippage 1%, commission 0.1% and 5 dollars an order: 9,995 / 101.101 = 98
    shares for 9,912.898, and 87.102 stay in cash."""
    rows = [(100, 105, 95, 102), (102, 125, 100, 120), (120, 120, 85, 90)]
    rows += [(90, 112, 90, 110)]
    results = _run(rows, {}, costs=(1.0, 0.001), commission_per_trade=5.0)
    benchmark = results.benchmark
    values = [p["value"] for p in benchmark["equity_curve"][:4]]
    assert values == [10_083.10, 11_847.10, 8_907.10, 10_867.10]
    assert benchmark["final_value"] == 10_867.10
    assert benchmark["total_return_pct"] == 8.67
    assert benchmark["max_drawdown_pct"] == -24.82  # 8,907.10 after 11,847.10


def test_benchmark_that_cannot_afford_a_share_stays_in_cash():
    rows = [(20_000, 20_000, 20_000, 20_000), (30_000, 30_000, 30_000, 30_000)]
    benchmark = _run(rows, {}, commission_per_trade=5.0).benchmark
    assert benchmark["final_value"] == 10_000.0
    assert benchmark["total_return_pct"] == 0.0

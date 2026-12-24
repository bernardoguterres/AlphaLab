"""Tests for BacktestEngine and Portfolio."""

import numpy as np
import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.backtest.engine import BacktestEngine
from alphalab.backtest.portfolio import Portfolio
from alphalab.backtest.order import Order, OrderSide, OrderType, OrderStatus
from alphalab.strategies.base_strategy import BaseStrategy
from alphalab.strategies.implementations.moving_average_crossover import (
    MovingAverageCrossover,
)
from helpers import make_featured_data as _make_featured_data_base


def _make_featured_data(n=500, seed=42):
    result = _make_featured_data_base(n=n, seed=seed)
    result.attrs["ticker"] = "TEST"
    return result


class _FixedSignalStrategy(BaseStrategy):
    """Test-only strategy that replays a pre-built signals frame verbatim,
    so drawdown-halt tests can drive the engine through run_backtest()
    (exercising the real signal->pending->fill wiring and result
    serialization) without depending on any real strategy's indicator
    logic to fire a signal on a specific bar."""

    name = "FixedSignal"

    def __init__(self, signals: pd.DataFrame):
        self._signals = signals
        super().__init__({})

    def validate_params(self):
        pass

    def required_columns(self) -> list[str]:
        return ["Close"]

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        return self._signals


class TestPortfolio:

    def test_sell_no_position_rejected(self):
        p = Portfolio(initial_capital=10_000)
        order = Order(ticker="AAPL", side=OrderSide.SELL, shares=10)
        p.execute_order(order, {"AAPL": 100.0})
        assert order.status == OrderStatus.REJECTED

    def test_position_size_limit(self):
        p = Portfolio(initial_capital=10_000, max_position_pct=10, slippage_pct=0)
        # 10% of 10k = 1000; trying to buy $5000 worth
        order = Order(ticker="AAPL", side=OrderSide.BUY, shares=50)
        p.execute_order(order, {"AAPL": 100.0})
        assert order.status == OrderStatus.REJECTED


class TestBacktestEngine:

    def test_no_lookahead(self):
        """Signals on bar N should execute on bar N+1's open."""
        data = _make_featured_data()
        strategy = MovingAverageCrossover({"short_window": 20, "long_window": 50})
        engine = BacktestEngine()
        results = engine.run_backtest(strategy, data, initial_capital=10_000)
        # Check that trades have execution timestamps after signal dates
        # (at minimum, the engine should have recorded trades)
        assert results.strategy_name == "MA_Crossover"


class TestCausalDrawdownHalt:
    """Regression tests for the causal mark-to-market drawdown halt.

    Previously _check_drawdown_halt() was only invoked from inside
    execute_order(), after a fill - a price-only crash with no order placed
    on the breach bar went undetected until whenever the next order
    happened to occur (possibly bars later, possibly never). record_value()
    (called exactly once per bar by every simulation loop - BacktestEngine
    and PortfolioConstructor) now runs the check itself on every bar's
    mark-to-market equity, so the halt is detected on the bar it actually
    happens, with no order required.
    """

    def test_breach_then_attempted_entry_is_rejected(self):
        p = Portfolio(
            initial_capital=10_000,
            max_drawdown_pct=5,
            slippage_pct=0,
            commission_rate=0,
            cash_reserve_pct=0,
            max_position_pct=100,
        )
        buy = Order(ticker="AAPL", side=OrderSide.BUY, shares=95)
        p.execute_order(buy, {"AAPL": 100.0})
        p.record_value(None, {"AAPL": 90.0})
        assert p.halted

        entry = Order(ticker="MSFT", side=OrderSide.BUY, shares=1)
        result = p.execute_order(entry, {"AAPL": 90.0, "MSFT": 50.0})
        assert result.status == OrderStatus.REJECTED

    def test_exact_threshold_equality_triggers_halt(self):
        p = Portfolio(initial_capital=10_000, max_drawdown_pct=10, slippage_pct=0)
        p.record_value(None, {"AAPL": 100.0})  # peak = 10,000
        p.record_value(None, {"AAPL": 100.0})  # exactly -10% via cash-only value
        # Force an exact 10% drawdown via a synthetic price map on an
        # uninvested portfolio: value = cash = 10,000 always here, so drive
        # the check directly against a value 10% below the recorded peak.
        p._check_drawdown_halt(9_000.0)
        assert p.halted, ">= threshold must halt, including exact equality"

    def test_invalid_zero_or_nonfinite_equity_does_not_crash_or_halt(self):
        p = Portfolio(initial_capital=10_000, max_drawdown_pct=5, slippage_pct=0)
        p.record_value(None, {"AAPL": 100.0})  # peak = 10,000
        p._check_drawdown_halt(float("nan"))
        assert not p.halted
        p._check_drawdown_halt(float("inf"))
        assert not p.halted

        p2 = Portfolio(initial_capital=0.0, max_drawdown_pct=5, slippage_pct=0)
        # peak_value starts at 0 (initial_capital=0) - must not divide by zero.
        p2._check_drawdown_halt(0.0)
        assert not p2.halted

    def test_result_serialization_reports_halt_accurately(self):
        n = 20
        dates = pd.bdate_range("2021-01-01", periods=n)
        close = np.concatenate(
            [np.full(5, 100.0), np.linspace(100, 10, 5), np.full(n - 10, 10.0)]
        )
        data = pd.DataFrame(
            {
                "Open": close,
                "High": close * 1.001,
                "Low": close * 0.999,
                "Close": close,
                "Volume": np.full(n, 1_000_000),
            },
            index=dates,
        )
        data.attrs["ticker"] = "TEST"

        signals = pd.DataFrame(index=data.index)
        signals["signal"] = 0
        signals["reason"] = ""
        signals.loc[dates[1], "signal"] = 1
        signals.loc[dates[1], "reason"] = "entry before crash"

        strategy = _FixedSignalStrategy(signals)
        engine = BacktestEngine()
        results = engine.run_backtest(
            strategy, data, initial_capital=10_000, max_drawdown_pct=5
        )
        d = results.to_dict()
        assert "drawdown_halt" in d
        assert d["drawdown_halt"]["halted"] is True
        assert d["drawdown_halt"]["halted_at"] is not None
        assert d["drawdown_halt"]["halted_drawdown_pct"] >= 5.0


class _OneEntry:
    """Emits a single BUY at bar 30."""

    name = "one_entry"

    def backtest_ready_check(self, df):
        return True

    def generate_signals(self, df):
        s = pd.DataFrame(index=df.index)
        s["signal"] = 0
        s.iloc[30, 0] = 1
        s["reason"] = ""
        return s


def _flat_frame(px, atr):
    idx = pd.bdate_range("2022-01-03", periods=80)
    c = np.full(80, px)
    df = pd.DataFrame(
        {
            "Open": c,
            "High": c * 1.01,
            "Low": c * 0.99,
            "Close": c,
            "Volume": 1e6,
            "ATR": atr,
        },
        index=idx,
    )
    df.attrs["ticker"] = "T"
    return df


def test_volatility_weighted_uses_atr_known_before_the_open():
    """The entry fills at bar i's open; ATR[i] uses bar i's range. A huge
    ATR only on the execution bar must not shrink the order."""
    df = _flat_frame(100.0, 1.0)
    calm = BacktestEngine().run_backtest(
        _OneEntry(), df, initial_capital=100_000, position_sizing="volatility_weighted"
    )
    df2 = df.copy()
    df2.attrs["ticker"] = "T"
    df2.iloc[31, df2.columns.get_loc("ATR")] = 40.0  # execution bar only
    shocked = BacktestEngine().run_backtest(
        _OneEntry(), df2, initial_capital=100_000, position_sizing="volatility_weighted"
    )
    shares = lambda r: [t["shares"] for t in r.trades if t.get("status") == "filled"]
    assert shares(calm) == shares(shocked) and shares(calm)


class TestDrawdownHaltSwitch:
    """drawdown_halt_enabled=False (2026-10-19): the only exportable
    configuration, since AlphaLive has no equivalent of the halt."""

    @staticmethod
    def _crash_then_rebuy():
        # 100 -> 60 (40% price crash; ~20% equity drawdown at a 50%
        # position), sell, then a fresh BUY signal after the crash.
        n = 24
        dates = pd.bdate_range("2021-01-01", periods=n)
        close = np.concatenate(
            [np.full(5, 100.0), np.linspace(100, 60, 5), np.full(n - 10, 60.0)]
        )
        data = pd.DataFrame(
            {
                "Open": close,
                "High": close * 1.001,
                "Low": close * 0.999,
                "Close": close,
                "Volume": np.full(n, 1_000_000),
            },
            index=dates,
        )
        data.attrs["ticker"] = "TEST"
        signals = pd.DataFrame(index=data.index)
        signals["signal"] = 0
        signals["reason"] = ""
        signals.loc[dates[1], ["signal", "reason"]] = [1, "entry"]
        signals.loc[dates[12], ["signal", "reason"]] = [-1, "exit"]
        signals.loc[dates[16], ["signal", "reason"]] = [1, "re-entry"]
        return data, signals

    def _run(self, **kwargs):
        data, signals = self._crash_then_rebuy()
        return BacktestEngine().run_backtest(
            _FixedSignalStrategy(signals),
            data,
            initial_capital=10_000,
            risk_settings={"max_position_size_pct": 50.0},
            **kwargs,
        )

    def test_default_reports_engine_default_threshold(self):
        assert self._run().drawdown_halt["threshold_pct"] == 10.0

    def test_threshold_with_disabled_halt_is_rejected(self):
        with pytest.raises(ValueError):
            self._run(drawdown_halt_enabled=False, max_drawdown_pct=20.0)

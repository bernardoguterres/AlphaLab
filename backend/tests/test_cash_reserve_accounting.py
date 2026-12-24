"""Regression and edge-case tests for cash reserve accounting, next-bar execution causality,
slippage/commission calculations, and drawdown halt enforcement.
"""

import numpy as np
import pandas as pd
import pytest

from alphalab.backtest.engine import BacktestEngine
from alphalab.backtest.order import Order, OrderSide, OrderStatus
from alphalab.backtest.portfolio import Portfolio

# ---------------------------------------------------------------------------
# 1. Cash reserve floors and boundary accounting
# ---------------------------------------------------------------------------


def test_cash_reserve_ratchet_and_replenishment():
    """Successive buys ratchet cash down to reserve floors; selling replenishes cash and restores buying power."""
    p = Portfolio(
        initial_capital=10_000.0,
        cash_reserve_pct=10.0,
        slippage_pct=0.0,
        commission_rate=0.0,
        max_position_pct=100.0,
    )
    # Buy 1: Spend $9,000 on 90 shares of A @ $100 -> cash = $1,000, reserve = $100
    res1 = p.execute_order(
        Order(ticker="A", side=OrderSide.BUY, shares=90), {"A": 100.0}
    )
    assert res1.status == OrderStatus.FILLED
    assert p.cash == 1_000.0

    # Buy 2: Spend $900 on 9 shares of B @ $100 -> cash = $100, reserve = $10
    res2 = p.execute_order(
        Order(ticker="B", side=OrderSide.BUY, shares=9), {"B": 100.0}
    )
    assert res2.status == OrderStatus.FILLED
    assert p.cash == 100.0

    # Buy 3: Attempting to spend $95 on 1 share of C @ $95 exceeds available $90 -> rejected
    res3 = p.execute_order(Order(ticker="C", side=OrderSide.BUY, shares=1), {"C": 95.0})
    assert res3.status == OrderStatus.REJECTED
    assert res3.reason == "Insufficient funds"

    # Sell 90 shares of A @ $100 -> cash = $100 + $9,000 = $9,100, reserve = $910, available = $8,190
    res_sell = p.execute_order(
        Order(ticker="A", side=OrderSide.SELL, shares=90), {"A": 100.0}
    )
    assert res_sell.status == OrderStatus.FILLED
    assert p.cash == 9_100.0

    # Buy 4: Can now afford 80 shares of C @ $100 ($8,000 <= $8,190) -> filled
    res4 = p.execute_order(
        Order(ticker="C", side=OrderSide.BUY, shares=80), {"C": 100.0}
    )
    assert res4.status == OrderStatus.FILLED
    assert p.cash == 1_100.0


# ---------------------------------------------------------------------------
# 2. Next-bar execution causality
# ---------------------------------------------------------------------------


class _SingleSignalStrategy:
    """Strategy helper that emits a single BUY on a specified bar index."""

    def __init__(self, target_bar_idx: int):
        self.target_bar_idx = target_bar_idx
        self.name = "single_signal"

    def backtest_ready_check(self, df):
        return True

    def generate_signals(self, df):
        s = pd.DataFrame(index=df.index)
        s["signal"] = 0
        s["reason"] = ""
        if 0 <= self.target_bar_idx < len(df):
            s.iloc[self.target_bar_idx, s.columns.get_loc("signal")] = 1
            s.iloc[self.target_bar_idx, s.columns.get_loc("reason")] = "entry_signal"
        return s


def test_next_bar_execution_causality_uses_next_open_price():
    """Signals generated on bar T close MUST execute causally at bar T+1 open price."""
    n = 12
    dates = pd.bdate_range("2024-01-02", periods=n)
    # Bar 0: Open=100, Close=102.
    # Bar 1: Open=110, Close=115.
    opens = np.full(n, 100.0)
    opens[1] = 110.0
    closes = np.full(n, 102.0)
    closes[1] = 115.0

    df = pd.DataFrame(
        {
            "Open": opens,
            "High": np.maximum(opens, closes) + 1.0,
            "Low": np.minimum(opens, closes) - 1.0,
            "Close": closes,
            "Volume": np.full(n, 100_000),
        },
        index=dates,
    )
    df.attrs["ticker"] = "CAUSAL_TEST"

    # Emit signal at Bar 0 (which completes at Bar 0 close)
    engine = BacktestEngine()
    engine.slippage = 0.0
    res = engine.run_backtest(
        _SingleSignalStrategy(target_bar_idx=0),
        df,
        initial_capital=10_000,
        position_sizing="equal_weight",
        drawdown_halt_enabled=False,
    )

    filled = [t for t in res.trades if t.get("status") == "filled"]
    assert len(filled) == 1
    # Trade execution MUST use Bar 1 Open ($110.0), NOT Bar 0 Close ($102.0) or Bar 0 Open ($100.0)
    assert filled[0]["filled_price"] == 110.0
    assert filled[0]["timestamp"] == str(dates[1])


# ---------------------------------------------------------------------------
# 3. Slippage and commission calculations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("requested_shares", [10, 15])
def test_sell_order_slippage_and_commission_accounting(requested_shares):
    """SELL order: exec_price = price * (1 - slippage), net proceeds = notional - commission."""
    p = Portfolio(
        initial_capital=10_000.0,
        slippage_pct=1.0,  # 1% slippage
        commission_rate=0.005,  # 0.5% rate
        commission_per_trade=10.0,  # $10 flat
        cash_reserve_pct=0.0,
        max_position_pct=100.0,
    )
    # Manually seed a 10-share position and set cash to $0
    p.positions["TEST"] = 10
    p.avg_cost["TEST"] = 100.0
    p.cash = 0.0

    order = Order(ticker="TEST", side=OrderSide.SELL, shares=requested_shares)
    res = p.execute_order(order, {"TEST": 100.0})

    assert res.status == OrderStatus.FILLED
    # exec_price = 100 * (1 - 0.01) = 99.0
    assert res.filled_price == 99.0
    assert res.shares == 10
    # slippage = 10 * 1.0 = 10.0
    assert res.slippage == 10.0
    # commission = 99.0 * 10 * 0.005 + 10.0 = 4.95 + 10.0 = 14.95
    assert res.commission == 14.95
    # proceeds = 99.0 * 10 - 14.95 = 990.0 - 14.95 = 975.05
    assert p.cash == pytest.approx(975.05, abs=1e-4)
    assert "TEST" not in p.positions


# ---------------------------------------------------------------------------
# 4. Drawdown halt enforcement
# ---------------------------------------------------------------------------


def test_drawdown_halt_boundary_and_permanence_under_recovery():
    """Check exact threshold equality triggers halt and price recovery never unhalts."""
    p = Portfolio(initial_capital=10_000.0, max_drawdown_pct=10.0, slippage_pct=0.0)
    p.record_value("2024-01-01", {})  # Peak = 10,000

    # Just below threshold (9.9999% drawdown) -> does not halt
    p._check_drawdown_halt(9_000.01, timestamp="2024-01-02")
    assert not p.halted

    # Exact equality (10.0000% drawdown) -> halts
    p._check_drawdown_halt(9_000.00, timestamp="2024-01-03")
    assert p.halted is True
    assert p.halted_at == "2024-01-03"
    assert p.halted_drawdown_pct == pytest.approx(10.0, abs=1e-4)

    # Market completely recovers past peak -> remains permanently halted
    p.record_value("2024-01-04", {})
    p._check_drawdown_halt(15_000.00, timestamp="2024-01-04")
    assert p.halted is True
    assert p.halted_at == "2024-01-03"  # First breach timestamp preserved

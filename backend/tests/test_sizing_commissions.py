"""Tests for position sizing with realistic commission rates, flat fees, slippage,
and tight cash boundary conditions.

Verifies that `_calculate_shares()` factors in `portfolio.commission_rate` alongside
`portfolio.slippage_pct` and `portfolio.commission_per_trade`, ensuring buy orders
never get rejected with 'Insufficient funds' while preserving proper position cap
headroom calculations.
"""

import math
import numpy as np
import pandas as pd
import pytest

from alphalab.backtest.engine import BacktestEngine
from alphalab.backtest.order import Order, OrderSide, OrderStatus
from alphalab.backtest.portfolio import Portfolio


def _make_ohlcv(prices: list[float], atr_val: float = 2.0) -> pd.DataFrame:
    """Helper to create dummy OHLCV data with ATR for testing."""
    n = len(prices)
    df = pd.DataFrame(
        {
            "Open": prices,
            "High": [p + 1.0 for p in prices],
            "Low": [p - 1.0 for p in prices],
            "Close": prices,
            "Volume": [1000.0] * n,
            "ATR": [atr_val] * n,
        },
        index=pd.date_range("2026-01-01", periods=n, freq="D"),
    )
    df.attrs["ticker"] = "TEST"
    return df


# ===========================================================================
# 2. Volatility-Weighted Sizing Tests
# ===========================================================================


def test_volatility_weighted_tight_cash_boundary():
    """Verify tight cash does not reject volatility-weighted orders with 'Insufficient funds'."""
    engine = BacktestEngine()
    p = Portfolio(
        initial_capital=2_000.0,
        commission_rate=0.002,  # 0.2%
        slippage_pct=0.05,  # 0.05%
        cash_reserve_pct=5.0,  # 5% reserve
        max_position_pct=100.0,
        max_loss_per_trade_pct=50.0,
    )
    # Available cash = 2000 * 0.95 = 1900.0
    price = 95.0
    data = _make_ohlcv([price, price], atr_val=0.5)
    shares = engine._calculate_shares(p, "TEST", price, "volatility_weighted", data, 1)
    assert shares > 0

    order = Order(ticker="TEST", side=OrderSide.BUY, shares=shares)
    res = p.execute_order(order, {"TEST": price})
    assert res.status == OrderStatus.FILLED
    assert res.reason != "Insufficient funds"


def test_volatility_weighted_atr_warmup():
    """Without prior ATR, volatility_weighted returns 0 shares (no silent fallback)."""
    engine = BacktestEngine()
    p = Portfolio(initial_capital=10_000.0)
    data = _make_ohlcv([100.0, 100.0], atr_val=2.0)

    # bar_idx = 0: prev = -1 -> no prior bar ATR
    assert (
        engine._calculate_shares(p, "TEST", 100.0, "volatility_weighted", data, 0) == 0
    )

    # ATR column missing entirely
    data_no_atr = data.drop(columns=["ATR"])
    assert (
        engine._calculate_shares(
            p, "TEST", 100.0, "volatility_weighted", data_no_atr, 1
        )
        == 0
    )

    # ATR is NaN
    data_nan = data.copy()
    data_nan.loc[data_nan.index[0], "ATR"] = float("nan")
    assert (
        engine._calculate_shares(p, "TEST", 100.0, "volatility_weighted", data_nan, 1)
        == 0
    )


# ===========================================================================
# 3. Flat USD Fee + Slippage + Commission Rate Interactions
# ===========================================================================


def test_cash_insufficient_for_flat_fee():
    """If available cash is less than or equal to commission_per_trade, size is 0."""
    engine = BacktestEngine()
    p = Portfolio(
        initial_capital=10.0,
        commission_per_trade=15.0,
        cash_reserve_pct=0.0,
    )
    data = _make_ohlcv([100.0, 100.0])
    shares = engine._calculate_shares(p, "TEST", 100.0, "equal_weight", data, 1)
    assert shares == 0


# ===========================================================================
# 4. Exhaustive Parameter Matrix Sweep
# ===========================================================================


@pytest.mark.parametrize("sizing", ["equal_weight", "volatility_weighted"])
def test_exhaustive_parameter_sweep_never_insufficient_funds(sizing):
    """Broad parameter sweep across prices, cash amounts, slippages, and commission
    rates to rigorously verify that an order sized by _calculate_shares NEVER gets
    rejected for 'Insufficient funds' or 'Position exceeds limit'.
    """
    engine = BacktestEngine()

    test_prices = [10.0, 50.0, 123.45, 250.0]
    test_cash_levels = [250.0, 1_000.0, 5_000.0, 20_000.0]
    test_comm_rates = [0.0, 0.001, 0.002, 0.005, 0.01]
    test_slippage_pcts = [0.0, 0.05, 0.1]
    test_flat_fees = [0.0, 1.0, 4.95]
    test_reserves = [0.0, 5.0, 10.0]

    for price in test_prices:
        for cash in test_cash_levels:
            for comm_rate in test_comm_rates:
                for slippage in test_slippage_pcts:
                    for flat_fee in test_flat_fees:
                        for reserve in test_reserves:
                            p = Portfolio(
                                initial_capital=cash,
                                commission_rate=comm_rate,
                                slippage_pct=slippage,
                                commission_per_trade=flat_fee,
                                cash_reserve_pct=reserve,
                                max_position_pct=100.0,
                                max_loss_per_trade_pct=10.0,
                            )
                            data = _make_ohlcv([price, price], atr_val=2.0)
                            shares = engine._calculate_shares(
                                p, "SWEEP", price, sizing, data, 1
                            )
                            if shares <= 0:
                                continue

                            order = Order(
                                ticker="SWEEP", side=OrderSide.BUY, shares=shares
                            )
                            res = p.execute_order(order, {"SWEEP": price})
                            assert res.status == OrderStatus.FILLED, (
                                f"Failed on sizing={sizing}, price={price}, cash={cash}, "
                                f"comm_rate={comm_rate}, slippage={slippage}, fee={flat_fee}, "
                                f"reserve={reserve}: {res.reason}"
                            )


# ===========================================================================
# 5. Full Engine End-to-End Simulation
# ===========================================================================

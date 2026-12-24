"""Tests for the Faber 10-month SMA tactical overlay benchmark."""

import numpy as np
import pandas as pd

from alphalab.backtest.faber_overlay import faber_overlay_returns


def _monthly_series(prices: list[float]) -> pd.Series:
    dates = pd.date_range("2018-01-31", periods=len(prices), freq="ME")
    return pd.Series(prices, index=dates)


class TestFaberOverlayReturns:
    def test_no_lookahead_first_period_signal_does_not_affect_first_return(self):
        prices = [100 + i for i in range(15)]
        returns = faber_overlay_returns(_monthly_series(prices), sma_months=10)
        assert np.isnan(returns.iloc[0])

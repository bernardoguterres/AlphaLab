"""Tests for trading strategies."""

import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.strategies.implementations.moving_average_crossover import (
    MovingAverageCrossover,
)
from alphalab.strategies.implementations.rsi_mean_reversion import RSIMeanReversion
from alphalab.strategies.implementations.momentum_breakout import MomentumBreakout
from alphalab.strategies.implementations.bollinger_breakout import BollingerBreakout
from alphalab.strategies.implementations.vwap_reversion import VWAPReversion
from helpers import make_featured_data as _make_featured_data


class TestMovingAverageCrossover:

    def test_cooldown_never_suppresses_an_exit(self):
        import pandas as pd

        sig = pd.DataFrame(
            {"signal": [1, 0, -1, 0, 1, 0, 0, 0, 1], "confidence": 0.0, "reason": "x"}
        )
        out = MovingAverageCrossover._apply_cooldown(sig.copy(), 3)
        # exit 2 bars after the entry survives; the re-entry 2 bars after the
        # exit is suppressed; the entry 6 bars after the exit survives
        assert list(out["signal"]) == [1, 0, -1, 0, 0, 0, 0, 0, 1]


class TestRSIMeanReversion:

    def test_invalid_bounds(self):
        with pytest.raises(ValueError):
            RSIMeanReversion({"oversold": 80, "overbought": 20})


class TestMomentumBreakout:

    def test_invalid_lookback(self):
        with pytest.raises(ValueError):
            MomentumBreakout({"lookback": 2})


class TestBollingerBreakout:

    def test_invalid_std_dev(self):
        with pytest.raises(ValueError):
            BollingerBreakout({"bb_std_dev": 0.0})


class TestVWAPReversion:
    def test_default_params(self):
        s = VWAPReversion()
        assert s.params["vwap_period"] == 20
        assert s.params["deviation_threshold"] == 2.0
        assert s.params["oversold"] == 30
        assert s.params["overbought"] == 70

    def test_invalid_period(self):
        with pytest.raises(ValueError):
            VWAPReversion({"vwap_period": 2})

    def test_invalid_deviation(self):
        with pytest.raises(ValueError):
            VWAPReversion({"deviation_threshold": 0.0})

    def test_invalid_rsi_bounds(self):
        with pytest.raises(ValueError):
            VWAPReversion({"oversold": 80, "overbought": 20})

    def test_generates_signals(self):
        data = _make_featured_data()
        s = VWAPReversion()
        signals = s.generate_signals(data)
        assert "signal" in signals.columns
        assert set(signals["signal"].unique()).issubset({-1, 0, 1})

"""Tests for RSISimple, BollingerRSICombo, and TrendAdaptiveRSI strategies."""

import numpy as np
import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.strategies.implementations.rsi_simple import RSISimple
from alphalab.strategies.implementations.bollinger_rsi_combo import BollingerRSICombo
from alphalab.strategies.implementations.trend_adaptive_rsi import TrendAdaptiveRSI


def _gen_with_injected_indicators(strategy, data, monkeypatch):
    """Drive a strategy's state machine with hand-set RSI/BB_* columns.

    Strategies compute RSI/Bollinger from their own parameters (2026-10);
    these scenario tests specify indicator values directly, so substitute
    the strategy module's indicator helpers with the injected columns."""
    import importlib

    mod = importlib.import_module(type(strategy).__module__)
    if "RSI" in data.columns and hasattr(mod, "rsi_ewm"):
        monkeypatch.setattr(
            mod, "rsi_ewm", lambda close, period: data["RSI"].reindex(close.index)
        )
    if "BB_Lower" in data.columns and hasattr(mod, "bollinger"):
        monkeypatch.setattr(
            mod,
            "bollinger",
            lambda close, period, std: (
                data["BB_Lower"],
                data["BB_Middle"],
                data["BB_Upper"],
            ),
        )
    return strategy.generate_signals(data)


class TestRSISimple:

    def test_invalid_bounds(self):
        with pytest.raises(ValueError):
            RSISimple({"oversold": 70, "overbought": 20})

    def test_required_columns(self):
        s = RSISimple()
        cols = s.required_columns()
        assert cols == ["Close"]  # computes RSI(period) itself

    def test_reason_populated_on_signal(self, monkeypatch):
        idx = pd.date_range("2022-01-01", periods=1)
        data = pd.DataFrame({"Close": [10]}, index=idx)
        data["RSI"] = [20]
        s = RSISimple()
        signals = _gen_with_injected_indicators(s, data, monkeypatch)
        assert "oversold" in signals["reason"].iloc[0]

    def test_empty_dataframe_does_not_crash(self):
        data = pd.DataFrame({"Close": [], "RSI": []})
        s = RSISimple()
        signals = s.generate_signals(data)
        assert len(signals) == 0


class TestBollingerRSICombo:
    def test_default_params(self):
        s = BollingerRSICombo()
        assert s.params["bb_period"] == 20
        assert s.params["rsi_oversold"] == 45
        assert s.params["rsi_overbought"] == 55
        assert s.params["exit_at_middle"] is True

    def test_invalid_bounds(self):
        with pytest.raises(ValueError):
            BollingerRSICombo({"rsi_oversold": 80, "rsi_overbought": 20})

    def test_exit_at_middle_band(self, monkeypatch):
        idx = pd.date_range("2022-01-01", periods=3)
        data = pd.DataFrame(
            {
                "Close": [10, 8, 10],
                "BB_Lower": [9, 9, 9],
                "BB_Middle": [10, 10, 10],
                "BB_Upper": [11, 11, 11],
                "RSI": [50, 30, 50],
            },
            index=idx,
        )
        s = BollingerRSICombo({"exit_at_middle": True})
        signals = _gen_with_injected_indicators(s, data, monkeypatch)
        assert signals["signal"].iloc[1] == 1  # entry
        assert signals["signal"].iloc[2] == -1  # exit at middle band reached

    def test_exit_on_rsi_overbought(self, monkeypatch):
        idx = pd.date_range("2022-01-01", periods=3)
        data = pd.DataFrame(
            {
                "Close": [12, 8, 8.5],
                "BB_Lower": [9, 9, 9],
                "BB_Middle": [12, 12, 12],
                "BB_Upper": [13, 13, 13],
                "RSI": [50, 30, 60],
            },
            index=idx,
        )
        s = BollingerRSICombo({"exit_at_middle": True})
        signals = _gen_with_injected_indicators(s, data, monkeypatch)
        assert signals["signal"].iloc[1] == 1
        # Price still below middle band, but RSI overbought triggers exit
        assert signals["signal"].iloc[2] == -1


class TestTrendAdaptiveRSI:

    def test_uptrend_buys_dip_above_range_threshold(self, monkeypatch):
        # Construct a clear uptrend: SMA rising >0.5% over lookback, price above SMA.
        n = 20
        idx = pd.date_range("2022-01-01", periods=n)
        sma = np.linspace(100, 110, n)  # rising sma, >0.5% over 5-bar lookback
        close = sma + 1  # price above sma -> uptrend
        rsi = np.full(n, 50.0)
        rsi[10] = 44  # below uptrend_buy=45 but above range_buy=35
        data = pd.DataFrame({"Close": close, "RSI": rsi, "SMA_50": sma}, index=idx)
        s = TrendAdaptiveRSI({"trend_sma": 50, "trend_lookback": 5})
        signals = _gen_with_injected_indicators(s, data, monkeypatch)
        assert signals["signal"].iloc[10] == 1
        assert "uptrend" in signals["reason"].iloc[10]

    def test_downtrend_sells_rip_at_lower_threshold(self, monkeypatch):
        n = 20
        idx = pd.date_range("2022-01-01", periods=n)
        sma = np.linspace(110, 100, n)  # falling sma -> downtrend
        close = sma - 1  # price below sma
        rsi = np.full(n, 50.0)
        rsi[5] = 30  # entry: below downtrend_buy=35
        rsi[10] = 56  # exit: above downtrend_sell=55
        data = pd.DataFrame({"Close": close, "RSI": rsi, "SMA_50": sma}, index=idx)
        s = TrendAdaptiveRSI({"trend_sma": 50, "trend_lookback": 5})
        signals = _gen_with_injected_indicators(s, data, monkeypatch)
        assert signals["signal"].iloc[5] == 1
        assert signals["signal"].iloc[10] == -1
        assert "downtrend" in signals["reason"].iloc[5]

    def test_range_regime_uses_standard_thresholds(self, monkeypatch):
        n = 20
        idx = pd.date_range("2022-01-01", periods=n)
        sma = np.full(n, 100.0)  # flat sma -> range regime
        close = sma.copy()
        rsi = np.full(n, 50.0)
        rsi[8] = 30  # below range_buy=35
        data = pd.DataFrame({"Close": close, "RSI": rsi, "SMA_50": sma}, index=idx)
        s = TrendAdaptiveRSI({"trend_sma": 50, "trend_lookback": 5})
        signals = _gen_with_injected_indicators(s, data, monkeypatch)
        assert signals["signal"].iloc[8] == 1
        assert "range" in signals["reason"].iloc[8]

    def test_nan_rows_are_skipped(self):
        n = 10
        idx = pd.date_range("2022-01-01", periods=n)
        sma = np.full(n, 100.0)
        close = np.full(n, 100.0)
        close[6] = np.nan
        rsi = np.full(n, 50.0)
        data = pd.DataFrame({"Close": close, "RSI": rsi, "SMA_50": sma}, index=idx)
        s = TrendAdaptiveRSI({"trend_sma": 50, "trend_lookback": 5})
        signals = s.generate_signals(data)
        assert signals["signal"].iloc[6] == 0

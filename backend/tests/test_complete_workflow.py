"""End-to-end workflow test simulating a real user session."""

import sys
import os
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.data.fetcher import DataFetcher
from alphalab.data.validator import DataValidator
from alphalab.data.processor import FeatureEngineer
from alphalab.strategies.implementations.moving_average_crossover import (
    MovingAverageCrossover,
)
from alphalab.backtest.engine import BacktestEngine
from alphalab.backtest.metrics import PerformanceMetrics


def _make_ohlcv(n=600, seed=42):
    rng = np.random.RandomState(seed)
    dates = pd.bdate_range("2020-01-01", periods=n)
    close = 100 + rng.randn(n).cumsum() * 0.4
    close = np.maximum(close, 10)
    high = close + rng.uniform(0, 2, n)
    low = close - rng.uniform(0, 2, n)
    opn = close + rng.uniform(-0.5, 0.5, n)
    high = np.maximum(high, np.maximum(opn, close))
    low = np.minimum(low, np.minimum(opn, close))
    volume = rng.randint(1_000_000, 10_000_000, n).astype(float)
    return pd.DataFrame(
        {"Open": opn, "High": high, "Low": low, "Close": close, "Volume": volume},
        index=dates,
    )


class TestCompleteWorkflow:
    """Simulate real user flow: fetch → validate → features → backtest → metrics."""

    def setup_method(self):
        self.raw_data = _make_ohlcv()
        self.validator = DataValidator()
        self.processor = FeatureEngineer()
        self.engine = BacktestEngine()
        self.metrics_calc = PerformanceMetrics()

    def _prepare_data(self):
        cleaned, report = self.validator.validate_and_clean(self.raw_data, "TEST")
        assert report.is_acceptable, f"Data quality too low: {report.confidence}"
        featured = self.processor.process(cleaned)
        featured.attrs["ticker"] = "TEST"
        return featured

    def test_monte_carlo_workflow(self):
        data = self._prepare_data()
        strategy = MovingAverageCrossover({"short_window": 20, "long_window": 50})
        results = self.engine.run_backtest(
            strategy, data, initial_capital=100_000, monte_carlo_runs=20
        )

        assert results.monte_carlo is not None
        assert results.monte_carlo["runs"] == 20
        assert "prob_profit" in results.monte_carlo
        assert 0 <= results.monte_carlo["prob_profit"] <= 1

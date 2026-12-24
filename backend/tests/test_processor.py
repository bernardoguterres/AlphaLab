"""Tests for FeatureEngineer (processor.py)."""

import numpy as np
import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.data.processor import FeatureEngineer


def _make_ohlcv(n=300, seed=42):
    rng = np.random.RandomState(seed)
    dates = pd.bdate_range("2022-01-01", periods=n)
    close = 100 + rng.randn(n).cumsum() * 0.5
    close = np.maximum(close, 10)
    high = close + rng.uniform(0, 2, n)
    low = close - rng.uniform(0, 2, n)
    opn = close + rng.uniform(-1, 1, n)
    high = np.maximum(high, np.maximum(opn, close))
    low = np.minimum(low, np.minimum(opn, close))
    volume = rng.randint(1_000_000, 10_000_000, n).astype(float)
    return pd.DataFrame(
        {"Open": opn, "High": high, "Low": low, "Close": close, "Volume": volume},
        index=dates,
    )


class TestFeatureEngineer:

    def test_bollinger_bands_relationship(self):
        df = _make_ohlcv()
        fe = FeatureEngineer()
        result = fe.process(df)
        valid = result.dropna(subset=["BB_Upper", "BB_Lower", "BB_Middle"])
        assert (valid["BB_Upper"] >= valid["BB_Middle"]).all()
        assert (valid["BB_Middle"] >= valid["BB_Lower"]).all()

    def test_missing_columns_raises(self):
        df = pd.DataFrame({"Close": [1, 2, 3]})
        fe = FeatureEngineer()
        with pytest.raises(ValueError, match="Missing required columns"):
            fe.process(df)

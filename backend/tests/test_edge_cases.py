"""Tests for edge cases that commonly break backtesting systems.

These tests ensure AlphaLab handles real-world data issues gracefully:
- Penny stocks, stock splits, delisted stocks
- Insufficient data, zero volume, NaN values
- Strategies with 0 trades, all losers, all winners
- Export with edge cases
"""

import numpy as np
import pandas as pd
import pytest
from unittest.mock import patch, MagicMock

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.data.processor import FeatureEngineer
from alphalab.strategies.implementations import MomentumBreakout
from alphalab.backtest.metrics import PerformanceMetrics


class TestDataQualityEdgeCases:
    """Test data quality edge cases."""

    def test_zero_volume_days(self):
        """Test ticker with zero volume days - verify volume-based strategies don't crash."""
        dates = pd.bdate_range("2023-01-01", periods=100)
        np.random.seed(42)

        close = 100 + np.cumsum(np.random.randn(100) * 2)
        high = close + np.abs(np.random.randn(100))
        low = close - np.abs(np.random.randn(100))
        open_ = close + np.random.randn(100) * 0.5
        volume = np.random.randint(1_000_000, 5_000_000, 100)

        # Set 10 random days to zero volume
        zero_vol_indices = np.random.choice(range(100), size=10, replace=False)
        volume[zero_vol_indices] = 0

        df = pd.DataFrame(
            {
                "Open": open_,
                "High": high,
                "Low": low,
                "Close": close,
                "Volume": volume,
            },
            index=dates,
        )

        processor = FeatureEngineer()
        processed = processor.process(df)

        # Volume-based strategy should handle zero volume
        strategy = MomentumBreakout(
            {
                "lookback": 20,
                "volume_surge_pct": 150,
                "rsi_min": 50,
                "stop_loss_atr_mult": 2.0,
                "trailing_stop_atr_mult": 3.0,
            }
        )

        signals = strategy.generate_signals(processed)

        # Should not crash
        assert signals is not None
        assert len(signals) == 100

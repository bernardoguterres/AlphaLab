"""Tests for portfolio optimization."""

import numpy as np
import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.backtest.portfolio_optimizer import (
    PortfolioOptimizer,
    extract_daily_returns,
    build_returns_matrix,
)


def _make_returns_matrix(n=252, n_strategies=3, seed=42):
    """Generate synthetic returns matrix for testing."""
    np.random.seed(seed)
    dates = pd.bdate_range("2020-01-01", periods=n)

    # Generate correlated returns
    returns_dict = {}
    for i in range(n_strategies):
        # Mean return: 8-12% annual
        mean_return = (0.08 + 0.04 * np.random.rand()) / 252
        # Volatility: 15-25% annual
        volatility = (0.15 + 0.10 * np.random.rand()) / np.sqrt(252)

        returns = np.random.normal(mean_return, volatility, n)
        returns_dict[f"Strategy_{i+1}"] = returns

    returns_df = pd.DataFrame(returns_dict, index=dates)
    return returns_df


class TestPortfolioOptimizer:
    """Tests for PortfolioOptimizer class."""

    def test_min_variance(self):
        """Test minimum variance optimization."""
        returns = _make_returns_matrix(n=252, n_strategies=3)
        optimizer = PortfolioOptimizer(returns)

        result = optimizer.optimize(method="min_variance")

        assert "optimal_weights" in result
        assert "expected_risk" in result
        assert len(result["optimal_weights"]) == 3
        assert abs(sum(result["optimal_weights"]) - 1.0) < 1e-4

        # Risk should be lower than equal weight
        eq_result = optimizer.optimize(method="equal_weight")
        assert (
            result["expected_risk"] <= eq_result["expected_risk"] + 0.01
        )  # Small tolerance

    def test_risk_parity(self):
        """Test risk parity optimization."""
        returns = _make_returns_matrix(n=252, n_strategies=3)
        optimizer = PortfolioOptimizer(returns)

        result = optimizer.optimize(method="risk_parity")

        assert "optimal_weights" in result
        assert len(result["optimal_weights"]) == 3
        assert abs(sum(result["optimal_weights"]) - 1.0) < 1e-4

        # All weights should be > 0 for risk parity
        assert all(w > 0 for w in result["optimal_weights"])

    def test_extract_daily_returns(self):
        """Test extracting returns from equity curve."""
        equity_curve = [
            {"date": "2020-01-01", "value": 100000},
            {"date": "2020-01-02", "value": 101000},
            {"date": "2020-01-03", "value": 100500},
        ]

        returns = extract_daily_returns(equity_curve)

        assert len(returns) == 2  # One less than equity points
        assert returns.iloc[0] == pytest.approx(0.01)
        assert returns.iloc[1] == pytest.approx(-0.00495, abs=1e-4)

    def test_invalid_method(self):
        """Test that invalid method raises error."""
        returns = _make_returns_matrix(n=252, n_strategies=3)
        optimizer = PortfolioOptimizer(returns)

        with pytest.raises(ValueError):
            optimizer.optimize(method="invalid_method")

    def test_build_returns_matrix_no_backtests(self):
        with pytest.raises(ValueError, match="No valid backtest results found"):
            build_returns_matrix([], {})

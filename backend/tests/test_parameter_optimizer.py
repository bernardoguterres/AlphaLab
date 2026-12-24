"""Tests for parameter optimization."""

import numpy as np
import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.backtest.parameter_optimizer import ParameterOptimizer
from alphalab.strategies.implementations import (
    MovingAverageCrossover,
    RSIMeanReversion,
)
from alphalab.backtest.engine import BacktestEngine
from alphalab.backtest.metrics import PerformanceMetrics
from alphalab.data.processor import FeatureEngineer


def _make_synthetic_data(n=500, seed=42):
    """Generate synthetic price data with features."""
    np.random.seed(seed)
    dates = pd.bdate_range("2020-01-01", periods=n)

    # Generate price data with trend and noise
    trend = np.linspace(100, 150, n)
    noise = np.random.normal(0, 5, n)
    close = trend + noise

    # OHLCV data
    high = close + np.abs(np.random.normal(0, 2, n))
    low = close - np.abs(np.random.normal(0, 2, n))
    open_ = close + np.random.normal(0, 1, n)
    volume = np.random.randint(1_000_000, 10_000_000, n)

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

    # Add features using FeatureEngineer
    processor = FeatureEngineer()
    featured = processor.process(df)
    return featured


class TestParameterOptimizer:
    """Tests for ParameterOptimizer class."""

    def test_walk_forward_never_backtests_test_data_for_parameter_selection(self):
        """Regression test for audit bug 3.3: the core of the bug was that
        every parameter combination was backtested directly against each
        fold's TEST data, and best_params was chosen from those test-data
        scores - grid search on the test set, not walk-forward validation.

        Wraps BacktestEngine.run_backtest with a spy that records exactly
        which dataset (by identity) each call received, then asserts that
        every combination-selection call used a fold's train_data or the
        full dataset (final selection) - never a fold's held-out test_data.
        Exactly one call per fold is allowed to touch that fold's test_data:
        evaluating the ALREADY-SELECTED winning combination.
        """
        data = _make_synthetic_data(n=500)
        optimizer = ParameterOptimizer()
        real_engine = BacktestEngine()
        metrics_calc = PerformanceMetrics()

        param_grid = {"short_window": [20, 50], "long_window": [100, 200]}
        n_folds = 3

        # _create_folds() slices with .iloc[], which allocates a NEW
        # DataFrame object every call - capture the exact fold objects
        # _walk_forward_optimize actually uses internally (not a second,
        # separately-allocated call) so identity comparison below is valid.
        real_create_folds = optimizer._create_folds
        captured_folds = {}

        def _spy_create_folds(data_arg, n_folds_arg):
            folds = real_create_folds(data_arg, n_folds_arg)
            captured_folds["folds"] = folds
            return folds

        optimizer._create_folds = _spy_create_folds

        calls = []
        real_run_backtest = real_engine.run_backtest

        class _SpyEngine:
            def run_backtest(self, *args, data, **kwargs):
                calls.append(id(data))
                return real_run_backtest(*args, data=data, **kwargs)

        result = optimizer.grid_search(
            strategy_class=MovingAverageCrossover,
            data=data,
            param_grid=param_grid,
            initial_capital=100_000,
            engine=_SpyEngine(),
            metrics_calc=metrics_calc,
            optimization_target="sharpe_ratio",
            walk_forward=True,
            n_folds=n_folds,
        )

        folds = captured_folds["folds"]
        train_ids = {id(train) for train, test in folds}
        test_ids = {id(test) for train, test in folds}

        # Every test_data dataset must be touched EXACTLY once per fold -
        # only for scoring that fold's already-selected winner, never for
        # comparing multiple combinations against each other.
        for test_id in test_ids:
            assert calls.count(test_id) == 1, (
                "a fold's test_data must be backtested exactly once (the "
                "selected winner's out-of-sample evaluation), not once per "
                "candidate parameter combination"
            )

        # Combination selection happens against train_data (many calls
        # expected - one per combination per fold) and the full dataset
        # (final parameter choice) - both are leakage-free by construction,
        # this just documents that selection calls did happen.
        assert any(call_id in train_ids for call_id in calls)
        assert calls.count(id(data)) >= 1  # final full-data selection + final_backtest

        assert result["walk_forward"] is True

    def test_optimization_targets(self):
        """Test different optimization targets."""
        data = _make_synthetic_data(n=400)
        optimizer = ParameterOptimizer()
        engine = BacktestEngine()
        metrics_calc = PerformanceMetrics()

        param_grid = {
            "short_window": [20, 50],
            "long_window": [100],
        }

        # Test each target
        for target in [
            "sharpe_ratio",
            "total_return_pct",
            "max_drawdown_pct",
            "win_rate",
        ]:
            result = optimizer.grid_search(
                strategy_class=MovingAverageCrossover,
                data=data,
                param_grid=param_grid,
                initial_capital=100_000,
                engine=engine,
                metrics_calc=metrics_calc,
                optimization_target=target,
                walk_forward=False,
            )

            assert result["optimization_target"] == target
            assert "best_score" in result
            # Best score should be finite (not NaN or inf)
            assert np.isfinite(result["best_score"])


@pytest.mark.parametrize("invalid_sharpe", [float("nan"), float("inf")])
def test_parameter_sweeps_exclude_non_finite_candidates(invalid_sharpe, monkeypatch):
    optimizer = ParameterOptimizer()
    engine = BacktestEngine()
    metrics = PerformanceMetrics()
    data = _make_synthetic_data(n=40)

    def calculate_all(equity_curve, trades):
        return {
            "risk": {"sharpe_ratio": scores.pop(0)},
            "drawdown": {"max_drawdown_pct": 0.0},
            "trades": {"total_trades": 0},
        }

    monkeypatch.setattr(metrics, "calculate_all", calculate_all)
    scores = [invalid_sharpe, 0.5]
    grid = optimizer.grid_search(
        MovingAverageCrossover,
        data,
        {"short_window": [2, 3], "long_window": [5]},
        100_000,
        engine,
        metrics,
    )
    assert grid["best_params"]["short_window"] == 3
    assert grid["best_score"] == 0.5
    assert len(grid["all_results"]) == 1

    scores = [invalid_sharpe, 0.5]
    heatmap = optimizer.generate_heatmap(
        MovingAverageCrossover,
        data,
        "short_window",
        [2, 3],
        "long_window",
        [5],
        {},
        100_000,
        engine,
        metrics,
    )
    assert heatmap["heatmap_data"] == [[None, 0.5]]


@pytest.mark.parametrize("bars", [29, 30])
def test_walk_forward_minimum_window(bars):
    optimizer = ParameterOptimizer()

    def optimize():
        return optimizer.grid_search(
            MovingAverageCrossover,
            _make_synthetic_data(n=bars),
            {"short_window": [2], "long_window": [5]},
            100_000,
            BacktestEngine(),
            PerformanceMetrics(),
            walk_forward=True,
            n_folds=2,
        )

    if bars == 29:
        with pytest.raises(ValueError, match="2 folds requires at least 30 bars.*29"):
            optimize()
    else:
        assert optimize()["n_folds"] == 2


def test_walk_forward_rejects_non_finite_final_metrics(monkeypatch):
    metrics = PerformanceMetrics()
    calculate_all = metrics.calculate_all

    def calculate_final_metrics(equity_curve, trades):
        result = calculate_all(equity_curve, trades)
        result["risk"]["sharpe_ratio"] = float("nan")
        return result

    # Return optimization scores its folds without calculating Sharpe.
    # The invalid metric only appears in the final full-window report.
    monkeypatch.setattr(metrics, "calculate_all", calculate_final_metrics)
    with pytest.raises(ValueError, match="Final backtest produced a non-finite metric"):
        ParameterOptimizer().grid_search(
            MovingAverageCrossover,
            _make_synthetic_data(n=60),
            {"short_window": [2], "long_window": [5]},
            100_000,
            BacktestEngine(),
            metrics,
            optimization_target="total_return_pct",
            walk_forward=True,
            n_folds=2,
        )


def _falling_data():
    """A long decline: every setting that buys loses money."""
    rng = np.random.default_rng(3)
    n = 400
    close = 200 * np.exp(np.cumsum(rng.normal(-0.004, 0.015, n)))
    open_ = close * (1 + rng.normal(0, 0.003, n))
    frame = pd.DataFrame(
        {
            "Open": open_,
            "High": np.maximum(open_, close) * 1.004,
            "Low": np.minimum(open_, close) * 0.996,
            "Close": close,
            "Volume": 1_000_000,
        },
        index=pd.bdate_range("2020-01-01", periods=n),
    )
    return FeatureEngineer().process(frame)


@pytest.mark.parametrize("walk_forward", [False, True])
@pytest.mark.parametrize("target", ["sharpe_ratio", "max_drawdown_pct"])
def test_settings_that_never_trade_are_not_the_best(target, walk_forward):
    """An RSI below 3 never occurs, so that setting stays in cash: Sharpe 0 and
    no drawdown. It won against every setting that traded."""
    result = ParameterOptimizer().grid_search(
        strategy_class=RSIMeanReversion,
        data=_falling_data(),
        param_grid={"oversold": [3, 35, 45], "use_bb_confirmation": [False]},
        initial_capital=100_000,
        engine=BacktestEngine(),
        metrics_calc=PerformanceMetrics(),
        optimization_target=target,
        walk_forward=walk_forward,
        n_folds=2,
    )
    assert result["best_params"]["oversold"] != 3
    if walk_forward:
        chosen = [f["selected_params"]["oversold"] for f in result["all_results"]]
        assert 3 not in chosen
    else:
        assert [r["params"]["oversold"] for r in result["all_results"]][-1] == 3
        assert result["all_results"][-1]["total_trades"] == 0

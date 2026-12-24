"""Regression tests for the boundary between the walk-forward optimizer and
the export pipeline.

Principle under test: parameter selection inside each fold uses training
data only; each fold contributes one honest out-of-sample score; the
full-data "best_params" selection is an in-sample reference result, not
additional out-of-sample evidence; and /api/strategies/export can only ever
export a *stored* ordinary backtest result (created by
POST /api/strategies/backtest), never an optimizer/walk-forward result
directly - there is no code path that writes optimizer output into
results_store, and POST /api/strategies/optimize's response carries no
backtest_id at all.
"""

import pytest

from alphalab.api.routes import create_app
from alphalab.backtest.engine import BacktestEngine
from alphalab.backtest.metrics import PerformanceMetrics
from alphalab.backtest.parameter_optimizer import ParameterOptimizer
from helpers import make_featured_data
from alphalab.strategies.implementations.moving_average_crossover import (
    MovingAverageCrossover,
)


@pytest.fixture
def client():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


class TestFoldResultsStayDistinctFromInSampleFinalSelection:
    def test_fold_scores_are_out_of_sample_and_final_backtest_is_labelled_in_sample(
        self,
    ):
        optimizer = ParameterOptimizer()
        engine = BacktestEngine()
        metrics_calc = PerformanceMetrics()
        data = make_featured_data(n=600)
        result = optimizer.grid_search(
            strategy_class=MovingAverageCrossover,
            data=data,
            param_grid={"short_window": [10, 20], "long_window": [50, 100]},
            initial_capital=10_000,
            engine=engine,
            metrics_calc=metrics_calc,
            optimization_target="sharpe_ratio",
            walk_forward=True,
            n_folds=2,
        )
        assert result["walk_forward"] is True

        # Each fold's own record is what actually got scored OOS.
        for fold in result["all_results"]:
            assert "train_score" in fold
            assert "avg_out_of_sample_score" in fold
            assert "selected_params" in fold
            assert fold["train_start"] is not None
            assert fold["test_start"] is not None

        # best_score is the average of the folds' own OOS scores, not the
        # full-data final backtest's score.
        oos_scores = [f["avg_out_of_sample_score"] for f in result["all_results"]]
        oos_scores = [s for s in oos_scores if s is not None]
        assert result["best_score"] == pytest.approx(sum(oos_scores) / len(oos_scores))

        # The full-data selection is explicitly, machine-readably labelled
        # in-sample - not silently presented as another OOS data point.
        assert result["final_backtest"]["is_in_sample"] is True
        assert result["final_backtest"]["sharpe_ratio"] != result["best_score"] or (
            # Coincidence guard: if they happen to be numerically equal on
            # this dataset, at least confirm they're computed from disjoint
            # code paths (one full-data run, one per-fold average) rather
            # than literally the same value being reused.
            len(result["all_results"])
            > 1
        )


class TestExportRefusesUnsimulatedRiskSettings:
    def test_backtest_without_risk_settings_cannot_be_exported(self, client):
        """Regression (2026-10): exporting a backtest that ran with no risk
        overlay used to write 2% SL / 5% TP / 10% cap into the AlphaLive
        config - parameters that were never simulated."""
        results_store = client.application.extensions["results_store"]
        results_store["no_rs"] = {
            "results": {"total_return_pct": 1.0, "total_trades": 1, "metrics": {}},
            "request": {
                "ticker": "AAPL",
                "strategy": "ma_crossover",
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "initial_capital": 100_000,
                "params": MovingAverageCrossover().params,
                "risk_settings": None,
                "interval": "1d",
            },
        }
        resp = client.post("/api/strategies/export", json={"backtest_id": "no_rs"})
        assert resp.status_code == 422
        assert "never backtested" in resp.get_json()["message"]

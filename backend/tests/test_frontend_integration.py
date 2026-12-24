"""Integration tests simulating frontend workflows.

These tests run against the Flask backend API and simulate the complete
workflows that the frontend performs. They verify end-to-end functionality
without requiring a browser.
"""

import json
import pytest
from unittest.mock import patch, MagicMock
import pandas as pd
import numpy as np

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.api.routes import create_app


@pytest.fixture
def client():
    """Create Flask test client."""
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client


@pytest.fixture
def mock_yfinance():
    """Mock yfinance ticker validation and price downloads."""
    with (
        patch("alphalab.data.fetcher.yf.Ticker") as mock_ticker,
        patch("alphalab.data.fetcher.yf.download") as mock_download,
    ):
        mock_ticker.return_value.info = {"regularMarketPrice": 100.0}
        # Create synthetic price data
        dates = pd.bdate_range("2020-01-01", periods=1000)
        np.random.seed(42)

        close = 100 + np.cumsum(np.random.randn(1000) * 0.5)
        high = close + np.abs(np.random.randn(1000) * 0.5)
        low = close - np.abs(np.random.randn(1000) * 0.5)
        open_ = close + np.random.randn(1000) * 0.3
        volume = np.random.randint(1_000_000, 10_000_000, 1000)

        mock_df = pd.DataFrame(
            {
                ("Open", "AAPL"): open_,
                ("High", "AAPL"): high,
                ("Low", "AAPL"): low,
                ("Close", "AAPL"): close,
                ("Volume", "AAPL"): volume,
            },
            index=dates,
        )

        mock_download.return_value = mock_df
        yield mock_download


class TestBatchBacktestFlow:
    """Test batch backtesting across multiple tickers."""

    def test_batch_backtest_flow(self, client, mock_yfinance):
        """Test batch backtest flow: fetch multiple tickers → batch backtest."""

        # Step 1: Fetch data for 3 tickers
        tickers = ["AAPL", "MSFT", "GOOGL"]

        fetch_response = client.post(
            "/api/data/fetch",
            json={
                "tickers": tickers,
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "interval": "1d",
            },
        )

        assert fetch_response.status_code == 200

        # Step 2: Run batch backtest
        batch_response = client.post(
            "/api/strategies/batch-backtest",
            json={
                "tickers": tickers,
                "strategy": "ma_crossover",
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "initial_capital": 100000,
                "params": {
                    "short_window": 50,
                    "long_window": 200,
                },
                "position_sizing": "equal_weight",
            },
        )

        assert batch_response.status_code == 200
        batch_data = batch_response.get_json()
        assert batch_data["status"] == "ok"

        results = batch_data["data"]

        # Verify results structure
        assert "results" in results
        assert "batch_summary" in results
        assert "errors" in results

        # Verify results array
        assert len(results["results"]) > 0

        # Verify results are sorted by Sharpe ratio (descending)
        sharpe_ratios = [r["sharpe_ratio"] for r in results["results"]]
        assert sharpe_ratios == sorted(sharpe_ratios, reverse=True)

        # Verify batch summary
        summary = results["batch_summary"]
        assert "total_tickers" in summary
        assert "successful" in summary
        assert "failed" in summary
        assert "profitable_count" in summary
        assert "avg_sharpe_ratio" in summary
        assert "runtime_seconds" in summary

        assert summary["total_tickers"] == 3


class TestPortfolioOptimizeFlow:
    """Test portfolio optimization workflow."""

    def test_portfolio_optimize_flow(self, client, mock_yfinance):
        """Test portfolio optimization: run 3 backtests → optimize."""

        # Step 1: Fetch data
        client.post(
            "/api/data/fetch",
            json={
                "tickers": ["AAPL"],
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "interval": "1d",
            },
        )

        # Step 2: Run 3 backtests with different strategies
        backtest_ids = []
        strategies = ["ma_crossover", "rsi_mean_reversion", "momentum_breakout"]

        for strategy in strategies:
            response = client.post(
                "/api/strategies/backtest",
                json={
                    "ticker": "AAPL",
                    "strategy": strategy,
                    "start_date": "2020-01-01",
                    "end_date": "2024-12-31",
                    "initial_capital": 100000,
                    "params": {},
                    "position_sizing": "equal_weight",
                    "monte_carlo_runs": 0,
                },
            )

            assert response.status_code == 200
            data = response.get_json()
            backtest_ids.append(data["data"]["backtest_id"])

        # Step 3: Optimize portfolio
        optimize_response = client.post(
            "/api/portfolio/optimize",
            json={
                "strategies": [
                    {
                        "backtest_id": backtest_ids[0],
                        "ticker": "AAPL",
                        "strategy": strategies[0],
                    },
                    {
                        "backtest_id": backtest_ids[1],
                        "ticker": "AAPL",
                        "strategy": strategies[1],
                    },
                    {
                        "backtest_id": backtest_ids[2],
                        "ticker": "AAPL",
                        "strategy": strategies[2],
                    },
                ],
                "method": "max_sharpe",
                "constraints": {
                    "max_weight_per_strategy": 0.5,
                    "min_weight_per_strategy": 0.1,
                    "target_return": None,
                },
            },
        )

        assert optimize_response.status_code == 200
        optimize_data = optimize_response.get_json()
        assert optimize_data["status"] == "ok"

        result = optimize_data["data"]

        # Verify result structure
        assert "optimal_weights" in result
        assert "expected_return" in result
        assert "expected_risk" in result
        assert "sharpe_ratio" in result
        assert "strategy_labels" in result
        assert "efficient_frontier" in result

        # Verify weights
        weights = result["optimal_weights"]
        assert len(weights) == 3

        # Weights should sum to 1.0 (within floating point tolerance)
        assert abs(sum(weights) - 1.0) < 0.01

        # Each weight should be within constraints
        for weight in weights:
            assert 0.1 <= weight <= 0.5

        # Verify efficient frontier
        frontier = result["efficient_frontier"]
        assert len(frontier) > 0

        for point in frontier:
            assert "return" in point
            assert "risk" in point
            assert "sharpe_ratio" in point


def test_volatility_weighted_backtest_export_is_refused(client, mock_yfinance):
    """Regression (2026-10 review): a volatility-weighted backtest exported
    silently, but AlphaLive sizes at max_position_size_pct of equity, so the
    live strategy would trade a different size from the backtest."""
    client.post(
        "/api/data/fetch",
        json={
            "tickers": ["AAPL"],
            "start_date": "2020-01-01",
            "end_date": "2024-12-31",
            "interval": "1d",
        },
    )
    bt = client.post(
        "/api/strategies/backtest",
        json={
            "ticker": "AAPL",
            "strategy": "ma_crossover",
            "start_date": "2020-01-01",
            "end_date": "2024-12-31",
            "initial_capital": 100000,
            "params": {},
            "position_sizing": "volatility_weighted",
            "monte_carlo_runs": 0,
            "risk_settings": {"stop_loss_pct": 2.0, "take_profit_pct": 5.0},
        },
    )
    assert bt.status_code == 200, bt.get_json()
    r = client.post(
        "/api/strategies/export",
        json={"backtest_id": bt.get_json()["data"]["backtest_id"]},
    )
    assert r.status_code == 422
    assert "equal_weight" in r.get_json()["message"]


def _fetch_and_backtest(client, **overrides):
    client.post(
        "/api/data/fetch",
        json={
            "tickers": ["AAPL"],
            "start_date": "2020-01-01",
            "end_date": "2024-12-31",
            "interval": "1d",
        },
    )
    body = {
        "ticker": "AAPL",
        "strategy": "ma_crossover",
        "start_date": "2020-01-01",
        "end_date": "2024-12-31",
        "initial_capital": 100000,
        "params": {},
        "position_sizing": "equal_weight",
        "monte_carlo_runs": 0,
        "risk_settings": {"stop_loss_pct": 2.0, "take_profit_pct": 5.0},
    }
    body.update(overrides)
    return client.post("/api/strategies/backtest", json=body)


class TestDrawdownHaltExport:
    """Regression (2026-10-19): every backtest simulated a portfolio
    drawdown halt (10% default) that the export silently dropped -
    AlphaLive has no equivalent, so such a backtest must not export."""

    def test_stored_result_without_halt_record_is_refused(self, client):
        client.application.extensions["results_store"]["legacy"] = {
            "results": {"total_return_pct": 0, "total_trades": 0, "metrics": {}},
            "request": {
                "ticker": "AAPL",
                "strategy": "ma_crossover",
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "initial_capital": 100_000,
                "params": {},
                "risk_settings": {"stop_loss_pct": 2.0},
                "interval": "1d",
            },
        }
        r = client.post("/api/strategies/export", json={"backtest_id": "legacy"})
        assert r.status_code == 422
        assert "unknown% drawdown halt" in r.get_json()["message"]

    def test_disabled_halt_with_threshold_is_rejected(self, client, mock_yfinance):
        bt = _fetch_and_backtest(
            client, drawdown_halt_enabled=False, max_drawdown_pct=20.0
        )
        assert bt.status_code in (400, 422)


@pytest.mark.parametrize("mode", ["batch", "grid", "walk_forward", "heatmap"])
@pytest.mark.parametrize(
    "halt", [{"max_drawdown_pct": 1}, {"drawdown_halt_enabled": False}]
)
def test_research_matches_single_backtest_settings(client, mock_yfinance, mode, halt):
    params = {"short_window": 10, "long_window": 30}
    body = {
        "ticker": "AAPL",
        "strategy": "ma_crossover",
        "start_date": "2020-01-01",
        "end_date": "2023-10-31",
        "risk_settings": {"max_position_size_pct": 90, "stop_loss_pct": 3},
        **halt,
    }
    single = client.post("/api/strategies/backtest", json={**body, "params": params})
    assert single.status_code == 200
    expected = single.json["data"]
    assert expected["total_trades"] > 0
    assert expected["drawdown_halt"]["halted"] == ("max_drawdown_pct" in halt)

    if mode == "batch":
        response = client.post(
            "/api/strategies/batch-backtest",
            json={**body, "tickers": ["AAPL"], "params": params},
        )
    elif mode == "heatmap":
        response = client.post(
            "/api/strategies/optimize/heatmap",
            json={
                **body,
                "param1_name": "short_window",
                "param1_min": 10,
                "param1_max": 10,
                "param1_step": 1,
                "param2_name": "long_window",
                "param2_min": 30,
                "param2_max": 30,
                "param2_step": 1,
            },
        )
    else:
        response = client.post(
            "/api/strategies/optimize",
            json={
                **body,
                "param_grid": {key: [value] for key, value in params.items()},
                "walk_forward": mode == "walk_forward",
                "n_folds": 2,
            },
        )
    assert response.status_code == 200
    data = response.json["data"]
    if mode == "heatmap":
        assert data["heatmap_data"][0][0] == pytest.approx(
            expected["metrics"]["risk"]["sharpe_ratio"]
        )
        return
    if mode == "batch":
        actual = data["results"][0]
    elif mode == "grid":
        actual = data["all_results"][0]
    else:
        actual = data["final_backtest"]
    # The single-backtest response serializes returns to two decimal places.
    assert round(actual["total_return_pct"], 2) == expected["total_return_pct"]
    if mode != "walk_forward":
        assert actual["total_trades"] == expected["total_trades"]


def test_short_window_is_not_reported_as_a_total_loss(client):
    from unittest.mock import Mock

    dates = pd.bdate_range("2025-02-03", periods=8)
    bars = pd.DataFrame(
        {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1000},
        index=dates,
    )
    fetcher = Mock()
    fetcher.fetch.return_value = {"data": bars, "metadata": {"from_cache": True}}
    client.application.extensions["fetcher"] = fetcher
    body = {
        "ticker": "AAPL",
        "strategy": "ma_crossover",
        "start_date": "2025-02-03",
        "end_date": "2025-02-12",
        "param_grid": {"short_window": [10], "long_window": [30]},
    }
    single = client.post("/api/strategies/backtest", json=body)
    batch = client.post(
        "/api/strategies/batch-backtest", json={**body, "tickers": ["AAPL"]}
    )
    compare = client.post(
        "/api/compare", json={**body, "strategies": ["ma_crossover", "rsi_simple"]}
    )
    optimize = client.post("/api/strategies/optimize", json=body)

    assert single.status_code == 422
    assert "8 bars" in single.json["message"]
    assert client.application.extensions["results_store"] == {}
    assert batch.json["data"]["results"] == []
    assert "8 bars" in batch.json["data"]["errors"][0]["error"]
    assert "8 bars" in compare.json["data"]["ma_crossover"]["error"]
    assert optimize.status_code == 400


def test_heatmap_honors_decimal_endpoints_without_overshooting(client, mock_yfinance):
    response = client.post(
        "/api/strategies/optimize/heatmap",
        json={
            "ticker": "AAPL",
            "strategy": "bollinger_breakout",
            "start_date": "2020-01-01",
            "end_date": "2023-10-31",
            "param1_name": "bb_period",
            "param1_min": 10,
            "param1_max": 19,
            "param1_step": 5,
            "param2_name": "bb_std_dev",
            "param2_min": 1.1,
            "param2_max": 1.3,
            "param2_step": 0.1,
        },
    )
    assert response.status_code == 200
    result = response.json["data"]
    assert result["param1_values"] == [10, 15]
    assert result["param2_values"] == [1.1, 1.2, 1.3]
    assert all(len(row) == 2 for row in result["heatmap_data"])
    assert len(result["heatmap_data"]) == 3
    assert all(cell is not None for row in result["heatmap_data"] for cell in row)


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        ({"param1_step": 0}, "positive step"),
        ({"param1_max": 9}, "max >= min"),
        ({"param1_max": 110}, "max 400 cells"),
    ],
)
def test_heatmap_rejects_invalid_grid_before_fetch(client, limits, message):
    fetcher = MagicMock()
    client.application.extensions["fetcher"] = fetcher
    body = {
        "ticker": "AAPL",
        "strategy": "ma_crossover",
        "start_date": "2020-01-01",
        "end_date": "2023-10-31",
        "param1_name": "short_window",
        "param1_min": 10,
        "param1_max": 20,
        "param1_step": 1,
        "param2_name": "long_window",
        "param2_min": 200,
        "param2_max": 204,
        "param2_step": 1,
    }
    response = client.post("/api/strategies/optimize/heatmap", json={**body, **limits})
    assert response.status_code == 400
    assert message in response.json["message"]
    fetcher.fetch.assert_not_called()


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"param2_name": "short_window"}, "different parameters"),
        ({"param1_min": 30, "param1_max": 35}, "No valid parameter combinations"),
    ],
)
def test_heatmap_reports_unusable_parameter_grids(
    client, mock_yfinance, changes, message
):
    body = {
        "ticker": "AAPL",
        "strategy": "ma_crossover",
        "start_date": "2020-01-01",
        "end_date": "2023-10-31",
        "param1_name": "short_window",
        "param1_min": 10,
        "param1_max": 15,
        "param1_step": 5,
        "param2_name": "long_window",
        "param2_min": 20,
        "param2_max": 25,
        "param2_step": 5,
    }
    response = client.post("/api/strategies/optimize/heatmap", json={**body, **changes})
    assert response.status_code == 400
    assert message in response.json["message"]

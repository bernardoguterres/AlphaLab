"""Invalid or oversized requests are rejected with a 4xx before any work runs.

Before this, bad strategy parameters and a non-list param_grid value reached
the catch-all handler as 500s, and monte_carlo_runs / the optimize grid had no
upper bound, so one request could occupy a worker indefinitely.
"""

import pytest

from alphalab.api.blueprints.backtest import STRATEGY_MAP, _build_strategy_or_400
from alphalab.api.routes import create_app
from alphalab.api.validators import MAX_MONTE_CARLO_RUNS, MAX_OPTIMIZE_COMBINATIONS

_BASE = {"ticker": "SPY", "start_date": "2020-01-01", "end_date": "2024-01-01"}


@pytest.fixture
def app():
    app = create_app()
    app.config["TESTING"] = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.mark.parametrize("runs", [-5, MAX_MONTE_CARLO_RUNS + 1])
def test_monte_carlo_runs_out_of_range_is_422(client, runs):
    resp = client.post(
        "/api/strategies/backtest",
        json={**_BASE, "strategy": "ma_crossover", "monte_carlo_runs": runs},
    )
    assert resp.status_code == 422
    assert "monte_carlo_runs" in resp.get_json()["message"]


@pytest.mark.parametrize(
    "grid,fragment",
    [
        ({"oversold": 30}, "oversold must be a non-empty list"),
        ({"oversold": []}, "oversold must be a non-empty list"),
        ({}, "at least one parameter"),
        (
            {"oversold": list(range(101)), "overbought": list(range(101))},
            f"max {MAX_OPTIMIZE_COMBINATIONS}",
        ),
    ],
)
def test_bad_optimize_grid_is_422(client, grid, fragment):
    resp = client.post(
        "/api/strategies/optimize",
        json={**_BASE, "strategy": "rsi_mean_reversion", "param_grid": grid},
    )
    assert resp.status_code == 422
    assert fragment in resp.get_json()["message"]


@pytest.mark.parametrize(
    "params",
    [
        {"short_window": 300},
        {"short_window": "abc"},
        {"short_window": None},
    ],
)
def test_invalid_strategy_params_are_400(app, params):
    with app.app_context():
        strategy, err = _build_strategy_or_400(STRATEGY_MAP["ma_crossover"], params)
    assert strategy is None
    response, status = err
    assert status == 400
    assert response.get_json()["message"].startswith("Invalid strategy parameters:")


def test_valid_strategy_params_build(app):
    with app.app_context():
        strategy, err = _build_strategy_or_400(
            STRATEGY_MAP["ma_crossover"], {"short_window": 20, "long_window": 100}
        )
    assert err is None and strategy is not None


@pytest.mark.parametrize(
    "path,target",
    [
        ("/api/strategies/backtest", {"ticker": "AAPL"}),
        ("/api/strategies/batch-backtest", {"tickers": ["AAPL", "MSFT"]}),
    ],
)
def test_invalid_params_rejected_before_any_data_fetch(client, app, path, target):
    app.extensions["fetcher"].fetch = lambda *a, **k: pytest.fail("fetched data")
    response = client.post(
        path,
        json={
            **target,
            "strategy": "ma_crossover",
            "start_date": "2022-01-01",
            "end_date": "2023-01-01",
            "params": {"short_window": 300},
        },
    )
    assert response.status_code == 400
    assert "Invalid strategy parameters" in response.get_json()["message"]

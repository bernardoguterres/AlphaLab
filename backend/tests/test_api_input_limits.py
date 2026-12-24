"""Invalid or oversized requests are rejected with a 4xx before any work runs.

Before this, bad strategy parameters and a non-list param_grid value reached
the catch-all handler as 500s, and monte_carlo_runs / the optimize grid had no
upper bound, so one request could occupy a worker indefinitely.
"""

import pytest

from alphalab.api.blueprints.backtest import STRATEGY_MAP, _build_strategy_or_400
from alphalab.api.routes import create_app
from alphalab.api.validators import (
    MAX_MONTE_CARLO_RUNS,
    MAX_OPTIMIZE_COMBINATIONS,
    BacktestRequest,
    BatchBacktestRequest,
    CompareRequest,
    FetchDataRequest,
)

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


_AXES = {
    "param1_name": "oversold",
    "param1_min": 20,
    "param1_max": 30,
    "param1_step": 10,
    "param2_name": "overbought",
    "param2_min": 70,
    "param2_max": 80,
    "param2_step": 10,
}
_REQUESTS = {
    "data/fetch": {"tickers": ["SPY"]},
    "strategies/backtest": {"strategy": "rsi_mean_reversion"},
    "strategies/optimize": {
        "strategy": "rsi_mean_reversion",
        "param_grid": {"oversold": [30]},
    },
    "strategies/optimize/heatmap": {"strategy": "rsi_mean_reversion", **_AXES},
    "strategies/batch-backtest": {
        "strategy": "rsi_mean_reversion",
        "tickers": ["SPY"],
    },
    "compare": {"strategies": ["rsi_mean_reversion", "ma_crossover"]},
}


@pytest.mark.parametrize("path", _REQUESTS)
def test_unusable_dates_and_capital_are_422(app, client, monkeypatch, path):
    """These used to reach the download code. A bad date was tried three times
    before failing, and an infinite capital ended in a 500."""
    monkeypatch.setattr(
        app.extensions["fetcher"], "fetch", lambda *a, **k: pytest.fail("fetched data")
    )
    bad = [
        ({"start_date": "2024-13-01"}, "YYYY-MM-DD"),
        ({"end_date": "yesterday"}, "YYYY-MM-DD"),
        ({"start_date": "2024-01-02"}, "must not be after"),
    ]
    if path != "data/fetch":
        bad += [
            ({"initial_capital": value}, ">= 1000")
            for value in (-5, 0, float("inf"), float("nan"))
        ]
    for override, message in bad:
        resp = client.post(
            f"/api/{path}", json={**_BASE, **_REQUESTS[path], **override}
        )
        assert resp.status_code == 422, (path, override)
        assert message in resp.get_json()["message"]


@pytest.mark.parametrize("ticker", ["BRK-B", "^GSPC", "BTC-USD", " spy "])
def test_yahoo_symbols_are_accepted_everywhere(ticker):
    dates = {"start_date": "2024-01-02", "end_date": "2024-01-02"}
    symbol = ticker.strip().upper()
    assert FetchDataRequest(tickers=[ticker], **dates).tickers == [symbol]
    request = BacktestRequest(ticker=ticker, strategy="ma_crossover", **dates)
    assert request.ticker == symbol


@pytest.mark.parametrize("ticker", ["", "../x", "A B", "TOOLONG", "AAPL;"])
def test_unusable_ticker_is_422(client, ticker):
    for path in ("strategies/backtest", "strategies/optimize", "compare"):
        resp = client.post(
            f"/api/{path}", json={**_BASE, **_REQUESTS[path], "ticker": ticker}
        )
        assert resp.status_code == 422, path
        assert "Invalid ticker" in resp.get_json()["message"]


def test_repeated_strategies_and_tickers_run_once():
    dates = {"start_date": "2020-01-01", "end_date": "2024-01-01"}
    compared = CompareRequest(
        ticker="SPY", strategies=["rsi_simple", "ma_crossover"] * 20, **dates
    )
    assert compared.strategies == ["rsi_simple", "ma_crossover"]
    batch = BatchBacktestRequest(
        tickers=["SPY", "spy", "QQQ"], strategy="ma_crossover", **dates
    )
    assert batch.tickers == ["SPY", "QQQ"]

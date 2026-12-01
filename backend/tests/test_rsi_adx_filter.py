from unittest.mock import Mock

import pandas as pd
import pytest

from alphalab.api import routes


@pytest.fixture
def rsi_backtest(monkeypatch):
    sessions = pd.bdate_range("2024-01-02", periods=222)
    close = pd.Series([100.0] * 220 + [99.0, 99.0], index=sessions)
    bars = pd.DataFrame(
        {
            "Open": close,
            "High": close + 0.50,
            "Low": close - 0.50,
            "Close": close,
            "Volume": 10_000,
        }
    )
    fetcher = Mock()
    fetcher.fetch.return_value = {"data": bars, "metadata": {"from_cache": True}}
    monkeypatch.setattr(routes, "DataFetcher", lambda: fetcher)
    app = routes.create_app()
    client = app.test_client()

    def run(flag, *, batch=False):
        endpoint = "batch-backtest" if batch else "backtest"
        tickers = {"tickers": ["AAPL"]} if batch else {"ticker": "AAPL"}
        return client.post(
            f"/api/strategies/{endpoint}",
            json={
                **tickers,
                "strategy": "rsi_mean_reversion",
                "start_date": sessions[0].date().isoformat(),
                "end_date": sessions[-1].date().isoformat(),
                "interval": "1d",
                "drawdown_halt_enabled": False,
                "risk_settings": {"stop_loss_pct": 10, "take_profit_pct": 20},
                "params": {
                    "rsi_period": 2,
                    "use_bb_confirmation": False,
                    "use_adx_filter": flag,
                    "adx_threshold": 25,
                },
            },
        )

    return app, client, run, fetcher


@pytest.mark.parametrize(
    "flag, expected_filter",
    [
        (False, False),
        ("false", False),
        ("OFF", False),
        (0, False),
        (True, True),
        ("yes", True),
    ],
)
def test_rsi_adx_filter_matches_export(rsi_backtest, flag, expected_filter):
    app, client, run, _ = rsi_backtest
    response = run(flag)
    assert response.status_code == 200, response.json

    result = response.json["data"]
    assert result["filled_orders"] == (0 if expected_filter else 1)
    assert [trade["side"] for trade in result["trades"]] == (
        [] if expected_filter else ["buy"]
    )

    backtest_id = result["backtest_id"]
    saved_params = app.extensions["results_store"][backtest_id]["request"]["params"]
    assert saved_params["use_adx_filter"] is expected_filter
    exported = client.post("/api/strategies/export", json={"backtest_id": backtest_id})
    assert exported.status_code == 200, exported.json
    assert exported.json["strategy"]["parameters"]["use_adx_filter"] is expected_filter


def test_batch_rsi_adx_filter_false_alias_matches_boolean(rsi_backtest):
    _, _, run, _ = rsi_backtest
    final_values = []
    for flag in (False, "false", True):
        response = run(flag, batch=True)
        assert response.status_code == 200, response.json
        data = response.json["data"]
        assert not data["errors"]
        final_values.append(data["results"][0]["final_value"])

    assert final_values[0] < final_values[2] == 100_000  # Only the entry incurs costs.
    assert final_values[1] == final_values[0]


@pytest.mark.parametrize("batch", [False, True], ids=["backtest", "batch"])
@pytest.mark.parametrize("flag", ["maybe", 2, None])
def test_rsi_rejects_invalid_adx_filter_before_fetch(rsi_backtest, flag, batch):
    _, _, run, fetcher = rsi_backtest
    response = run(flag, batch=batch)

    assert response.status_code == 422, response.json
    assert response.json["message"] == "params: use_adx_filter must be a valid boolean"
    fetcher.fetch.assert_not_called()

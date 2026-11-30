from unittest.mock import Mock

import pandas as pd
import pytest

from alphalab.api import routes


@pytest.fixture
def bollinger_backtest(monkeypatch):
    fetcher = Mock()
    monkeypatch.setattr(routes, "DataFetcher", lambda: fetcher)
    app = routes.create_app()
    client = app.test_client()

    def run(volume_filter, volume_surge=False):
        sessions = pd.bdate_range("2024-01-02", periods=32)
        close = pd.Series([100.0] * 30 + [104.0, 104.0], index=sessions)
        bars = pd.DataFrame(
            {
                "Open": close,
                "High": close + 0.25,
                "Low": close - 0.25,
                "Close": close,
                "Volume": 1000,
            }
        )
        if volume_surge:
            bars.loc[sessions[-2], "Volume"] = 3000
        fetcher.fetch.return_value = {"data": bars}

        return client.post(
            "/api/strategies/backtest",
            json={
                "ticker": "TEST",
                "strategy": "bollinger_breakout",
                "start_date": sessions[0].date().isoformat(),
                "end_date": sessions[-1].date().isoformat(),
                "interval": "1d",
                "params": {"confirmation_bars": 1, "volume_filter": volume_filter},
                "risk_settings": {"stop_loss_pct": 10, "take_profit_pct": 20},
                "drawdown_halt_enabled": False,
            },
        )

    return app, client, run, fetcher


@pytest.mark.parametrize(
    "volume_filter, volume_surge, expected_filter, expected_buys",
    [
        ("false", False, False, 1),
        (0, False, False, 1),
        (False, False, False, 1),
        (True, False, True, 0),
        (True, True, True, 1),
    ],
)
def test_bollinger_volume_filter_matches_export(
    bollinger_backtest, volume_filter, volume_surge, expected_filter, expected_buys
):
    app, client, run, _ = bollinger_backtest
    response = run(volume_filter, volume_surge)
    assert response.status_code == 200, response.json

    result = response.json["data"]
    backtest_id = result["backtest_id"]
    exported = client.post("/api/strategies/export", json={"backtest_id": backtest_id})
    assert exported.status_code == 200, exported.json
    assert exported.json["strategy"]["parameters"]["volume_filter"] is expected_filter
    assert result["filled_orders"] == expected_buys
    trade_sides = [trade["side"].lower() for trade in result["trades"]]
    assert trade_sides == ["buy"] * expected_buys
    saved_params = app.extensions["results_store"][backtest_id]["request"]["params"]
    assert saved_params["volume_filter"] is expected_filter


def test_bollinger_rejects_invalid_volume_filter_before_fetch(bollinger_backtest):
    _, _, run, fetcher = bollinger_backtest
    response = run("maybe")

    assert response.status_code == 422, response.json
    assert "volume_filter" in response.json["message"]
    fetcher.fetch.assert_not_called()

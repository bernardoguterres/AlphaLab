from unittest.mock import Mock, call

import pandas as pd
import pytest

from alphalab.api import routes


@pytest.fixture
def rsi_sweep(monkeypatch):
    sessions = pd.bdate_range("2024-01-02", periods=224)
    close = pd.Series([100.0] * 220 + [99.0, 99.0, 101.0, 101.0], index=sessions)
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
    client = routes.create_app().test_client()
    start, end = sessions[0].date().isoformat(), sessions[-1].date().isoformat()

    def post(mode, **options):
        return client.post(
            f"/api/strategies/{mode}",
            json={
                "ticker": "AAPL",
                "strategy": "rsi_mean_reversion",
                "start_date": start,
                "end_date": end,
                "interval": "1d",
                "drawdown_halt_enabled": False,
                "risk_settings": {"stop_loss_pct": 50, "take_profit_pct": 100},
                **options,
            },
        )

    return post, fetcher.fetch, call("AAPL", start, end, "1d")


_HEATMAP_AXES = {
    "param1_name": "rsi_period",
    "param1_min": 2,
    "param1_max": 2,
    "param1_step": 1,
    "param2_name": "adx_threshold",
    "param2_min": 25,
    "param2_max": 25,
    "param2_step": 1,
}


def test_rsi_heatmap_axis_overrides_invalid_fixed_adx_flag(rsi_sweep):
    post, fetch, expected_fetch = rsi_sweep
    axes = {
        **_HEATMAP_AXES,
        "param2_name": "use_adx_filter",
        "param2_min": 0,
        "param2_max": 1,
    }
    response = post(
        "optimize/heatmap",
        **axes,
        fixed_params={"use_bb_confirmation": False, "use_adx_filter": "maybe"},
    )
    fetch.assert_called_once_with(*expected_fetch.args)
    assert response.status_code == 200, response.json
    data = response.json["data"]
    assert data["param2_values"] == [0, 1]
    assert [row[0] for row in data["heatmap_data"]] == pytest.approx([-17.7881, 0])


@pytest.mark.parametrize("flag", ["maybe", 2, None])
@pytest.mark.parametrize("mode", ["optimize", "optimize/heatmap"])
def test_rsi_sweeps_reject_invalid_effective_adx_flag_before_fetch(
    rsi_sweep, mode, flag
):
    post, fetch, _ = rsi_sweep
    field = "param_grid" if mode == "optimize" else "fixed_params"
    options = (
        {"param_grid": {"use_adx_filter": [False, flag]}}
        if mode == "optimize"
        else {**_HEATMAP_AXES, "fixed_params": {"use_adx_filter": flag}}
    )
    response = post(mode, **options)

    assert response.status_code == 422, response.json
    assert (
        response.json["message"] == f"{field}: use_adx_filter must be a valid boolean"
    )
    fetch.assert_not_called()

from unittest.mock import Mock, patch

import numpy as np
import pandas as pd
import pytest

from alphalab.api.routes import create_app
from alphalab.backtest.engine import BacktestEngine


@pytest.mark.parametrize("training_entry", [False, True], ids=["flat", "training-buy"])
def test_greenblatt_walk_forward_warms_indicators_without_training_positions(
    training_entry,
):
    fold_size = 24 if training_entry else 16
    dates = pd.date_range("2024-01-05", periods=3 * fold_size, freq="W-FRI")
    close = np.full(len(dates), 100.0)
    if training_entry:
        # Trigger an earlier cross without triggering an exit before the
        # held-out window. The fold still needs its own flat starting state.
        close[12] = 110.0
    close[fold_size : fold_size + 2] = 110.0
    close[fold_size + 2 :] = 130.0
    bars = pd.DataFrame(
        {
            "Open": close,
            "High": close + 0.5,
            "Low": close - 0.5,
            "Close": close,
            "Volume": 1_000_000,
        },
        index=dates,
    )
    fetcher = Mock()
    fetcher.fetch.return_value = {"data": bars}
    with patch("alphalab.api.routes.DataFetcher", return_value=fetcher):
        client = create_app().test_client()

    response = client.post(
        "/api/strategies/optimize",
        json={
            "ticker": "AAPL",
            "strategy": "greenblatt_weekly",
            "interval": "1wk",
            "start_date": dates[0].date().isoformat(),
            "end_date": dates[-1].date().isoformat(),
            "param_grid": {"fast_sma": [7], "slow_sma": [12]},
            "risk_settings": {"stop_loss_pct": 25.0, "take_profit_pct": 100.0},
            "drawdown_halt_enabled": False,
            "optimization_target": "total_return_pct",
            "walk_forward": True,
            "n_folds": 2,
        },
    )
    assert response.status_code == 200, response.get_json()
    fold = response.get_json()["data"]["all_results"][0]
    assert pd.Timestamp(fold["test_start"]) == dates[fold_size]
    assert pd.Timestamp(fold["test_end"]) == dates[2 * fold_size - 1]
    # The first test close crosses up, buys on the next open and marks at
    # 130. No signal or portfolio state from the training fold carries over.
    assert fold["avg_out_of_sample_score"] == pytest.approx(1.79505)


@pytest.mark.parametrize(
    ("cross_in_training", "cooldown_days", "expected_return"),
    [(False, 0, 1.9700625), (True, 0, 0), (False, 20, 1.9700625)],
    ids=["held-out-cross", "queued-training-buy", "fresh-cooldown"],
)
def test_ma_crossover_walk_forward_starts_fresh_with_warm_indicators(
    cross_in_training, cooldown_days, expected_return
):
    dates = pd.bdate_range("2024-01-02", periods=60)
    # The training buy falls within the 20-bar cooldown of the held-out cross.
    training = [100.0] * 8 + [105.0] * 5 + [110.0] * 7
    if cross_in_training:
        training = [110.0] * 19 + [120.0]
    close = training + [120.0] * 2 + [150.0] * 18 + list(range(149, 129, -1))
    bars = pd.DataFrame(
        {"Open": close, "Close": close, "Volume": 1_000_000}, index=dates
    )
    bars.loc[dates[20:22], "Open"] = [118.0, 125.0]
    bars["High"] = bars[["Open", "Close"]].max(axis=1) + 0.5
    bars["Low"] = bars[["Open", "Close"]].min(axis=1) - 0.5
    fetcher = Mock()
    fetcher.fetch.return_value = {"data": bars}
    with patch("alphalab.api.routes.DataFetcher", return_value=fetcher):
        client = create_app().test_client()

    response = client.post(
        "/api/strategies/optimize",
        json={
            "ticker": "AAPL",
            "strategy": "ma_crossover",
            "interval": "1d",
            "start_date": dates[0].date().isoformat(),
            "end_date": dates[-1].date().isoformat(),
            "initial_capital": 100_000,
            "param_grid": {
                "short_window": [2],
                "long_window": [5],
                "volume_confirmation": [False],
                "cooldown_days": [cooldown_days],
            },
            "risk_settings": {"stop_loss_pct": 50.0, "take_profit_pct": 100.0},
            "drawdown_halt_enabled": False,
            "optimization_target": "total_return_pct",
            "walk_forward": True,
            "n_folds": 2,
        },
    )
    assert response.status_code == 200, response.get_json()
    fold = response.get_json()["data"]["all_results"][0]
    assert pd.Timestamp(fold["test_start"]) == dates[20]
    assert pd.Timestamp(fold["test_end"]) == dates[39]
    # The held-out cross buys 79 shares at the next open ($125 plus 0.05%
    # slippage) and marks at $150. A cross on the last training bar cannot buy.
    assert fold["avg_out_of_sample_score"] == pytest.approx(expected_return, abs=1e-9)


@pytest.mark.parametrize(
    "surge, training_entry, expected_return",
    [(True, False, 1.79505), (False, False, 0.0), (True, True, 1.79505)],
    ids=["held-out-breakout", "no-volume-surge", "fresh-position-and-cooldown"],
)
def test_momentum_walk_forward_warms_breakout_lookbacks(
    surge, training_entry, expected_return
):
    dates = pd.bdate_range("2024-01-02", periods=60)
    close = np.array([100.0] * 20 + [110.0] * 2 + [130.0] * 38)
    if training_entry:
        close[18:20] = 105.0
    bars = pd.DataFrame(
        {
            "Open": close,
            "Close": close,
            "High": close + 0.5,
            "Low": close - 0.5,
            "Volume": 1000,
        },
        index=dates,
    )
    if surge:
        bars.loc[dates[20], "Volume"] = 3000
    if training_entry:
        bars.loc[dates[18], "Volume"] = 3000
    fetcher = Mock()
    fetcher.fetch.return_value = {"data": bars}
    with patch("alphalab.api.routes.DataFetcher", return_value=fetcher):
        client = create_app().test_client()

    response = client.post(
        "/api/strategies/optimize",
        json={
            "ticker": "SPY",
            "strategy": "momentum_breakout",
            "interval": "1d",
            "start_date": dates[0].date().isoformat(),
            "end_date": dates[-1].date().isoformat(),
            "initial_capital": 100_000,
            "param_grid": {"lookback": [5], "volume_avg_period": [10]},
            "risk_settings": {"stop_loss_pct": 50.0, "take_profit_pct": 100.0},
            "drawdown_halt_enabled": False,
            "optimization_target": "total_return_pct",
            "walk_forward": True,
            "n_folds": 2,
        },
    )

    assert response.status_code == 200, response.get_json()
    first, second = response.get_json()["data"]["all_results"]
    assert pd.Timestamp(first["test_start"]) == dates[20]
    # 90 shares fill at $110.055 and finish the fold at $130.
    assert first["avg_out_of_sample_score"] == pytest.approx(expected_return)
    assert second["avg_out_of_sample_score"] == 0


@pytest.mark.parametrize(
    "prior_close, entry_volume, expected",
    [(105.0, 3000, 1.79505), (100.0, 3000, 0.0), (105.0, 1000, 0.0)],
    ids=["confirmed-breakout", "missing-confirmation", "no-volume-surge"],
)
def test_bollinger_walk_forward_uses_prior_confirmation_and_volume(
    prior_close, entry_volume, expected
):
    dates = pd.bdate_range("2024-01-02", periods=60)
    close = np.r_[
        [100.0] * 19, prior_close, 110.0, 110.0, np.linspace(112, 130, 18), [130.0] * 20
    ]
    bars = pd.DataFrame(
        {
            "Open": close,
            "Close": close,
            "High": close + 0.5,
            "Low": close - 0.5,
            "Volume": 1000,
        },
        index=dates,
    )
    bars.loc[dates[20], "Volume"] = entry_volume
    fetcher = Mock()
    fetcher.fetch.return_value = {"data": bars}
    with patch("alphalab.api.routes.DataFetcher", return_value=fetcher):
        client = create_app().test_client()

    response = client.post(
        "/api/strategies/optimize",
        json={
            "ticker": "SPY",
            "strategy": "bollinger_breakout",
            "interval": "1d",
            "start_date": dates[0].date().isoformat(),
            "end_date": dates[-1].date().isoformat(),
            "initial_capital": 100_000,
            "param_grid": {
                "bb_period": [5],
                "bb_std_dev": [1],
                "confirmation_bars": [2],
            },
            "risk_settings": {"stop_loss_pct": 50.0, "take_profit_pct": 100.0},
            "drawdown_halt_enabled": False,
            "optimization_target": "total_return_pct",
            "walk_forward": True,
            "n_folds": 2,
        },
    )
    assert response.status_code == 200, response.get_json()
    first, second = response.get_json()["data"]["all_results"]
    assert pd.Timestamp(first["test_start"]) == dates[20]
    # A confirmed signal buys 90 shares at $110.055 and marks at $130.
    assert first["avg_out_of_sample_score"] == pytest.approx(expected)
    assert second["avg_out_of_sample_score"] == 0


@pytest.mark.parametrize(
    "strategy, param_grid",
    [
        ("bollinger_rsi_combo", {"bb_period": [5], "bb_std": [1], "rsi_period": [5]}),
        ("rsi_simple", {"overbought": [51]}),
        (
            "rsi_mean_reversion",
            {
                "rsi_period": [5],
                "overbought": [51],
                "use_bb_confirmation": [False],
                "use_adx_filter": [False],
            },
        ),
        (
            "vwap_reversion",
            {
                "vwap_period": [5],
                "rsi_period": [5],
                "deviation_threshold": [1],
                "cooldown_days": [0],
            },
        ),
        (
            "trend_adaptive_rsi",
            {
                "trend_sma": [10],
                "rsi_period": [5],
                "uptrend_sell": [51],
                "downtrend_sell": [51],
                "range_sell": [51],
            },
        ),
    ],
)
@pytest.mark.parametrize(
    "dip, training_entry, expected",
    [(True, False, 2.2089), (False, False, 0.0), (True, True, 2.2089)],
    ids=["held-out-dip", "no-dip", "fresh-position"],
)
def test_walk_forward_warms_rsi_for_first_held_out_dip(
    strategy, param_grid, dip, training_entry, expected
):
    dates = pd.bdate_range("2024-01-02", periods=60)
    close = np.array([100.0] * 22 + [110.0] * 38)
    if training_entry:
        close[18:20] = 95.0
    if dip:
        close[20] = 90.0
    bars = pd.DataFrame({"Open": close, "Close": close, "Volume": 1000}, index=dates)
    if dip:
        bars.loc[dates[21], "Open"] = 90.0
    bars["High"] = bars[["Open", "Close"]].max(axis=1) + 0.5
    bars["Low"] = bars[["Open", "Close"]].min(axis=1) - 0.5
    fetcher = Mock()
    fetcher.fetch.return_value = {"data": bars}
    with patch("alphalab.api.routes.DataFetcher", return_value=fetcher):
        client = create_app().test_client()

    response = client.post(
        "/api/strategies/optimize",
        json={
            "ticker": "SPY",
            "strategy": strategy,
            "interval": "1d",
            "start_date": dates[0].date().isoformat(),
            "end_date": dates[-1].date().isoformat(),
            "initial_capital": 100_000,
            "param_grid": param_grid,
            "risk_settings": {"stop_loss_pct": 50.0, "take_profit_pct": 100.0},
            "drawdown_halt_enabled": False,
            "optimization_target": "total_return_pct",
            "walk_forward": True,
            "n_folds": 2,
        },
    )
    assert response.status_code == 200, response.get_json()
    first, second = response.get_json()["data"]["all_results"]
    assert pd.Timestamp(first["test_start"]) == dates[20]
    # The dip buys 111 shares at $90.045 and the rebound exits at $109.945.
    assert first["avg_out_of_sample_score"] == pytest.approx(expected)
    assert second["avg_out_of_sample_score"] == 0


@pytest.mark.parametrize(
    "phase, non_finite",
    [("training", False), ("held-out", False), ("held-out", True)],
)
def test_walk_forward_rejects_partial_fold_coverage(phase, non_finite, monkeypatch):
    dates = pd.bdate_range("2024-01-02", periods=60)
    close = np.linspace(100, 130, len(dates))
    bars = pd.DataFrame(
        {
            "Open": close,
            "Close": close,
            "High": close + 0.5,
            "Low": close - 0.5,
            "Volume": 1000,
        },
        index=dates,
    )
    fetcher = Mock()
    fetcher.fetch.return_value = {"data": bars}
    with patch("alphalab.api.routes.DataFetcher", return_value=fetcher):
        client = create_app().test_client()

    run_backtest = BacktestEngine.run_backtest
    failed_start = dates[0 if phase == "training" else 20]
    failures = []

    def fail_one_window(engine, *, data, **kwargs):
        if len(data) == 20 and data.index[0] == failed_start:
            failures.append(data.index[0])
            if non_finite:
                result = run_backtest(engine, data=data, **kwargs)
                result.final_value = float("nan")
                return result
            raise ValueError("Injected fold failure")
        return run_backtest(engine, data=data, **kwargs)

    monkeypatch.setattr(BacktestEngine, "run_backtest", fail_one_window)
    response = client.post(
        "/api/strategies/optimize",
        json={
            "ticker": "SPY",
            "strategy": "ma_crossover",
            "interval": "1d",
            "start_date": dates[0].date().isoformat(),
            "end_date": dates[-1].date().isoformat(),
            "param_grid": {"short_window": [2], "long_window": [5]},
            "optimization_target": "total_return_pct",
            "walk_forward": True,
            "n_folds": 2,
        },
    )

    assert failures == [failed_start]
    assert response.status_code == 400, response.get_json()
    payload = response.get_json()
    assert "fold 1 of 2" in payload["message"]
    assert phase in payload["message"]
    assert "data" not in payload

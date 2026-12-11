from email.utils import parsedate_to_datetime
from unittest.mock import Mock

import pandas as pd
import pytest

from alphalab.api.routes import create_app
from alphalab.backtest.engine import BacktestEngine
from alphalab.data import fetcher
from alphalab.data.cache_manager import CacheManager


@pytest.mark.parametrize("overrun", [False, True], ids=["in-window", "overrun"])
@pytest.mark.parametrize("mode", ["grid", "heatmap", "walk_forward"])
def test_research_uses_inclusive_request_window(monkeypatch, tmp_path, mode, overrun):
    dates = pd.bdate_range("2024-01-02", periods=211)
    bars = pd.DataFrame({"Open": 100.0, "Volume": 1000.0}, index=dates)
    bars["Close"] = [100.0] * 200 + [
        101,
        101,
        97,
        100,
        100,
        100,
        100,
        100,
        106,
        101,
        104,
    ]
    bars.loc[dates[203], "Open"] = 98.0
    bars.loc[dates[[200, 208]], "Volume"] = 1200.0
    bars["High"] = bars[["Open", "Close"]].max(axis=1) + 0.1
    bars["Low"] = bars[["Open", "Close"]].min(axis=1) - 0.1

    # With 209 in-window bars, adding one bar changes the two fold boundaries.
    first = 1 if mode == "walk_forward" else 0
    stop = None if overrun else -1
    download = Mock(return_value=bars.iloc[first:stop].copy())
    monkeypatch.setattr(
        fetcher.yf, "Ticker", Mock(return_value=Mock(info={"regularMarketPrice": 100}))
    )
    monkeypatch.setattr(fetcher.yf, "download", download)
    app = create_app()
    app.extensions["fetcher"].cache = CacheManager(tmp_path / "prices")
    client = app.test_client()

    params = {"short_window": 50, "long_window": 200}
    body = {
        "ticker": "SPY",
        "strategy": "ma_crossover",
        "start_date": dates[first].date().isoformat(),
        "end_date": "2024-10-21",
        "interval": "1d",
        "initial_capital": 10_000,
        "drawdown_halt_enabled": False,
        "risk_settings": {
            "commission_per_trade": 5,
            "max_position_size_pct": 10,
            "stop_loss_pct": 20,
            "take_profit_pct": 50,
        },
    }

    # The single backtest seeds the real cache and provides the reference score.
    single = client.post("/api/strategies/backtest", json={**body, "params": params})
    assert single.status_code == 200, single.json
    reference = single.json["data"]
    last_bar = parsedate_to_datetime(reference["equity_curve"][-1]["date"]).date()
    assert last_bar.isoformat() == body["end_date"]
    if mode != "walk_forward":
        assert reference["final_value"] == 9974.66

    if mode == "heatmap":
        response = client.post(
            "/api/strategies/optimize/heatmap",
            json={
                **body,
                "param1_name": "short_window",
                "param1_min": 50,
                "param1_max": 50,
                "param1_step": 1,
                "param2_name": "long_window",
                "param2_min": 200,
                "param2_max": 200,
                "param2_step": 1,
            },
        )
    else:
        response = client.post(
            "/api/strategies/optimize",
            json={
                **body,
                "param_grid": {key: [value] for key, value in params.items()},
                "optimization_target": "total_return_pct",
                "walk_forward": mode == "walk_forward",
                "n_folds": 2,
            },
        )
    assert response.status_code == 200, response.json
    download.assert_called_once()
    result = response.json["data"]

    expected_return = (reference["final_value"] / body["initial_capital"] - 1) * 100
    # The single-backtest response rounds its final value to cents.
    return_tolerance = 0.005 / body["initial_capital"] * 100
    if mode == "heatmap":
        assert result["heatmap_data"] == [
            [reference["metrics"]["risk"]["sharpe_ratio"]]
        ]
    elif mode == "grid":
        assert result["best_score"] == pytest.approx(
            expected_return, abs=return_tolerance
        )
    else:
        assert [
            tuple(
                pd.Timestamp(fold[key])
                for key in ("train_end", "test_start", "test_end")
            )
            for fold in result["all_results"]
        ] == [
            (dates[69], dates[70], dates[138]),
            (dates[138], dates[139], pd.Timestamp(body["end_date"])),
        ]
        assert result["final_backtest"]["total_return_pct"] == pytest.approx(
            expected_return, abs=return_tolerance
        )


@pytest.mark.parametrize("source", ["provider", "parquet"])
@pytest.mark.parametrize(
    ("route", "options"),
    [
        ("optimize", {"param_grid": {"short_window": [5], "long_window": [10]}}),
        (
            "optimize",
            {
                "param_grid": {"short_window": [5], "long_window": [10]},
                "walk_forward": True,
                "n_folds": 2,
            },
        ),
        (
            "optimize/heatmap",
            {
                "param1_name": "short_window",
                "param1_min": 5,
                "param1_max": 5,
                "param1_step": 1,
                "param2_name": "long_window",
                "param2_min": 10,
                "param2_max": 10,
                "param2_step": 1,
            },
        ),
        ("backtest", {}),
        ("compare", {"strategies": ["ma_crossover", "rsi_mean_reversion"]}),
        ("batch-backtest", {"tickers": ["SPY"]}),
    ],
    ids=["grid", "walk-forward", "heatmap", "single", "compare", "batch"],
)
def test_backtest_routes_use_bar_timezone(
    monkeypatch, tmp_path, route, options, source
):
    # Local midnight moves from 05:00 to 04:00 UTC across daylight saving time.
    dates = pd.bdate_range("2024-03-01", periods=32, tz="America/New_York", name="Date")
    close = pd.Series(range(100, 132), index=dates, dtype=float)
    bars = pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": 1000.0,
        }
    )
    expected = dates[1:-1]
    start, end = (date.strftime("%Y-%m-%d") for date in expected[[0, -1]])
    download = Mock(return_value=bars.copy())
    monkeypatch.setattr(fetcher.yf, "download", download)
    monkeypatch.setattr(
        fetcher.yf, "Ticker", Mock(return_value=Mock(info={"regularMarketPrice": 100}))
    )
    cache = CacheManager(tmp_path / "prices")
    if source == "parquet":
        cache.put("SPY", "1d", start, end, bars)
    app = create_app()
    app.extensions["fetcher"].cache = cache

    # Capture the actual simulation index before HTTP date serialization.
    simulated = []
    simulate = BacktestEngine._simulate

    def record_simulation(engine, data, *args, **kwargs):
        simulated.append(data.index)
        return simulate(engine, data, *args, **kwargs)

    monkeypatch.setattr(BacktestEngine, "_simulate", record_simulation)
    path = "/api/compare" if route == "compare" else f"/api/strategies/{route}"
    response = app.test_client().post(
        path,
        json={
            "ticker": "SPY",
            "strategy": "ma_crossover",
            "start_date": start,
            "end_date": end,
            **options,
        },
    )
    assert response.status_code == 200, response.json
    if route == "batch-backtest":
        assert response.json["data"]["errors"] == []
    if route == "compare":
        assert len(simulated) == 2, response.json
    if options.get("walk_forward"):
        assert len(response.json["data"]["all_results"]) == 2
        assert all(index.isin(expected).all() for index in simulated)
        pd.testing.assert_index_equal(simulated[-1], expected)
    else:
        assert simulated, response.json
        for index in simulated:
            pd.testing.assert_index_equal(index, expected)
    if source == "parquet":
        download.assert_not_called()
    else:
        download.assert_called_once()


@pytest.mark.parametrize(
    ("timezone", "start", "end", "first_utc", "next_utc"),
    [
        (
            "America/Sao_Paulo",
            "2018-11-04",
            "2018-11-04",
            "2018-11-04 03:00",
            "2018-11-05 02:00",
        ),
        (
            "America/Havana",
            "2024-11-03",
            "2024-11-03",
            "2024-11-03 04:00",
            "2024-11-04 05:00",
        ),
        (
            "America/New_York",
            "2024-03-09",
            "2024-03-10",
            "2024-03-09 05:00",
            "2024-03-11 04:00",
        ),
        (
            "America/Sao_Paulo",
            "2018-11-02",
            "2018-11-03",
            "2018-11-02 03:00",
            "2018-11-04 03:00",
        ),
        (
            "America/Havana",
            "2024-11-01",
            "2024-11-02",
            "2024-11-01 04:00",
            "2024-11-03 04:00",
        ),
    ],
    ids=[
        "skipped-midnight",
        "repeated-midnight",
        "late-bar-on-short-day",
        "end-before-skipped-midnight",
        "end-before-repeated-midnight",
    ],
)
def test_backtest_includes_all_bars_on_local_date(
    monkeypatch, tmp_path, timezone, start, end, first_utc, next_utc
):
    expected = pd.date_range(first_utc, next_utc, freq="h", tz="UTC", inclusive="left")
    # Surround the window with a bar on each neighboring local date.
    hour = pd.Timedelta(hours=1)
    dates = pd.date_range(expected[0] - hour, expected[-1] + hour, freq="h")
    close = pd.Series(range(100, 100 + len(dates)), index=dates.tz_convert(timezone))
    bars = pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": 1000.0,
        }
    )
    monkeypatch.setattr(fetcher.yf, "download", Mock(return_value=bars))
    monkeypatch.setattr(
        fetcher.yf, "Ticker", Mock(return_value=Mock(info={"regularMarketPrice": 100}))
    )
    app = create_app()
    app.extensions["fetcher"].cache = CacheManager(tmp_path / "prices")

    response = app.test_client().post(
        "/api/strategies/backtest",
        json={
            "ticker": "SPY",
            "strategy": "ma_crossover",
            "start_date": start,
            "end_date": end,
            "params": {"short_window": 5, "long_window": 10},
        },
    )

    assert response.status_code == 200, response.json
    actual = [
        parsedate_to_datetime(bar["date"])
        for bar in response.json["data"]["equity_curve"]
    ]
    assert actual == list(expected)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2024-11-03 01:00", "2024-11-03 02:00", slice(3, 5)),
        ("2024-11-03T00:00-05:00", "2024-11-03T00:00-05:00", slice(2, 3)),
        ("2024-11-03", "2024-11-03T00:00-04:00", slice(1, 2)),
        ("2024-11-03T00:00-05:00", "2024-11-03", slice(2, 5)),
    ],
    ids=["naive-times", "offset-times", "date-start", "date-end"],
)
def test_date_filter_preserves_explicit_timestamp_bounds(start, end, expected):
    dates = pd.date_range("2024-11-03 03:00", periods=5, freq="h", tz="UTC").tz_convert(
        "America/Havana"
    )
    bars = pd.DataFrame({"Close": range(100, 105)}, index=dates)

    result = BacktestEngine._filter_dates(bars, start, end)

    pd.testing.assert_frame_equal(result, bars.iloc[expected])

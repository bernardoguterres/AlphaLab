"""A backtest covering less of the requested window than asked must say so
(E2E finding, Nov 2026: a corrupted cache entry ending 14 months early was
served as a normal result with no warning)."""

from unittest.mock import Mock

import pandas as pd
import pytest

from alphalab.api.helpers import _coverage_warnings
from alphalab.api.routes import create_app


def _idx(start, end, freq="B"):
    return pd.date_range(start, end, freq=freq)


def test_full_coverage_has_no_warning():
    assert (
        _coverage_warnings(_idx("2020-01-02", "2024-12-31"), "2020-01-01", "2024-12-31")
        == []
    )


def test_data_ending_early_is_reported():
    w = _coverage_warnings(_idx("2020-01-01", "2023-10-31"), "2020-01-01", "2024-12-31")
    assert len(w) == 1 and "Data ends 2023-10-31" in w[0] and "2024-12-31" in w[0]


def test_data_starting_late_is_reported():
    w = _coverage_warnings(_idx("2021-06-01", "2024-12-31"), "2020-01-01", "2024-12-31")
    assert len(w) == 1 and "Data starts 2021-06-01" in w[0]


def test_future_end_and_weekly_slack_are_not_gaps():
    future = (pd.Timestamp.today() + pd.Timedelta(days=60)).strftime("%Y-%m-%d")
    today = pd.Timestamp.today().normalize()
    assert (
        _coverage_warnings(
            _idx("2020-01-01", today - pd.Timedelta(days=3)), "2020-01-01", future
        )
        == []
    )
    weekly = pd.date_range("2020-01-06", "2024-12-23", freq="W-MON")
    assert _coverage_warnings(weekly, "2020-01-01", "2024-12-31", "1wk") == []


@pytest.mark.parametrize(
    ("dates", "interval"),
    [
        (["2023-01-13", "2023-01-17"], "1d"),  # Holiday weekend
        (["2023-01-06", "2023-01-20"], "1wk"),
        (["2023-01-01", "2023-02-01"], "1mo"),
    ],
)
def test_ordinary_cadence_does_not_warn(dates, interval):
    assert _coverage_warnings(pd.DatetimeIndex(dates), *dates, interval) == []


@pytest.mark.parametrize(
    ("dates", "interval"),
    [
        (["2023-01-06", "2023-01-27"], "1wk"),
        (["2023-01-01", "2023-03-01"], "1mo"),
    ],
)
def test_long_interior_gap_uses_cadence_slack(dates, interval):
    warnings = _coverage_warnings(pd.DatetimeIndex(dates), *dates, interval)
    assert len(warnings) == 1
    assert "gap" in warnings[0]
    assert all(day in warnings[0] for day in dates)


def test_interior_gaps_use_sorted_unique_civil_dates_in_requested_window():
    index = pd.DatetimeIndex(
        [
            "2023-02-01 20:00",
            "2023-01-10 20:00",
            "2023-01-03 10:00",
            "2023-01-03 20:00",
            "2022-12-01 20:00",
        ],
        tz="America/New_York",
    )
    assert _coverage_warnings(index, "2023-01-03", "2023-01-10") == []


@pytest.mark.parametrize("route", ["backtest", "batch-backtest"])
def test_backtest_response_warns_about_a_long_interior_gap(
    route, monkeypatch, tmp_path
):
    from alphalab.api.routes import create_app
    from alphalab.data import fetcher
    from alphalab.data.cache_manager import CacheManager

    dates = _idx("2023-01-02", "2023-03-31")
    dates = dates[(dates < "2023-02-01") | (dates >= "2023-03-01")]
    close = pd.Series(range(100, 100 + len(dates)), index=dates)
    raw = pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": 1e6,
        }
    )

    class SyntheticTicker:
        info = {"regularMarketPrice": 100}

    monkeypatch.setattr(fetcher.yf, "Ticker", lambda ticker: SyntheticTicker())
    monkeypatch.setattr(fetcher.yf, "download", lambda *args, **kwargs: raw.copy())
    app = create_app()
    app.extensions["fetcher"].cache = CacheManager(tmp_path / "prices")
    body = {
        "strategy": "ma_crossover",
        "start_date": "2023-01-02",
        "end_date": "2023-03-31",
    }
    if route == "backtest":
        body.update(ticker="SPY", monte_carlo_runs=0)
    else:
        body.update(tickers=["SPY"])

    response = app.test_client().post(f"/api/strategies/{route}", json=body)
    assert response.status_code == 200, response.json
    data = response.json["data"]
    result = data if route == "backtest" else data["results"][0]
    warnings = result["data_quality_warnings"]
    assert any(
        "gap" in warning and "2023-01-31" in warning and "2023-03-01" in warning
        for warning in warnings
    ), warnings


def test_compare_warnings_follow_each_strategys_bar_interval(monkeypatch, tmp_path):
    from alphalab.api.routes import create_app
    from alphalab.data import fetcher
    from alphalab.data.cache_manager import CacheManager

    daily = _idx("2022-01-03", "2022-12-30")
    daily = daily[(daily < "2022-02-01") | (daily >= "2022-03-01")]
    weekly = _idx("2022-01-03", "2022-12-26", "W-MON")
    downloads = []

    def download(*args, interval, **kwargs):
        downloads.append(interval)
        dates = {"1d": daily, "1wk": weekly}[interval]
        close = 100 + pd.Series(range(len(dates)), index=dates) / 10
        return pd.DataFrame(
            {
                "Open": close,
                "High": close + 1,
                "Low": close - 1,
                "Close": close,
                "Volume": 1e6,
            }
        )

    class SyntheticTicker:
        info = {"regularMarketPrice": 100}

    monkeypatch.setattr(fetcher.yf, "Ticker", lambda ticker: SyntheticTicker())
    monkeypatch.setattr(fetcher.yf, "download", download)
    app = create_app()
    app.extensions["fetcher"].cache = CacheManager(tmp_path / "prices")
    daily_strategies = ["ma_crossover", "rsi_mean_reversion"]

    response = app.test_client().post(
        "/api/compare",
        json={
            "ticker": "SPY",
            "start_date": "2022-01-03",
            "end_date": "2022-12-30",
            "strategies": [*daily_strategies, "greenblatt_weekly"],
        },
    )

    assert downloads == ["1d", "1wk"]
    assert response.status_code == 200, response.json
    results = response.json["data"]
    for strategy in daily_strategies:
        assert results[strategy]["interval"] == "1d"
        assert len(results[strategy]["equity_curve"]) == len(daily)
        assert results[strategy]["data_quality_warnings"] == [
            "Data gap between 2022-01-31 and 2022-03-01 (29 calendar days between bars)"
        ]
    assert results["greenblatt_weekly"]["interval"] == "1wk"
    assert len(results["greenblatt_weekly"]["equity_curve"]) == len(weekly)
    assert results["greenblatt_weekly"]["data_quality_warnings"] == []


def test_backtest_response_carries_the_warning(monkeypatch):
    """Through the real endpoint with a stub fetcher returning short data."""
    import numpy as np

    from alphalab.api.routes import create_app

    idx = _idx("2020-01-01", "2023-10-31")
    close = 100 + np.cumsum(np.random.default_rng(1).normal(0, 1, len(idx)))
    df = pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": 1e6,
        },
        index=idx,
    )
    app = create_app()
    monkeypatch.setattr(
        app.extensions["fetcher"],
        "fetch",
        lambda *a, **k: {"data": df, "from_cache": True},
    )
    resp = (
        app.test_client()
        .post(
            "/api/strategies/backtest",
            json={
                "ticker": "AAPL",
                "strategy": "ma_crossover",
                "params": {"short_window": 20, "long_window": 50},
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        .get_json()
    )
    assert resp["status"] == "ok"
    assert any(
        "Data ends 2023-10-31" in w for w in resp["data"]["data_quality_warnings"]
    )


GAP_WARNING = (
    "Data gap between 2022-01-31 and 2022-03-01 (29 calendar days between bars)"
)
WINDOW = {"ticker": "SPY", "start_date": "2022-01-03", "end_date": "2022-12-30"}


@pytest.fixture
def gapped_daily_app(monkeypatch, tmp_path):
    """App whose yfinance returns daily SPY bars with February 2022 missing."""
    from alphalab.api.routes import create_app
    from alphalab.data import fetcher
    from alphalab.data.cache_manager import CacheManager

    daily = _idx(WINDOW["start_date"], WINDOW["end_date"])
    daily = daily[(daily < "2022-02-01") | (daily >= "2022-03-01")]
    close = 100 + pd.Series(range(len(daily)), index=daily) / 10
    bars = pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": 1e6,
        }
    )
    ticker = Mock(return_value=Mock(info={"regularMarketPrice": 100}))
    download = Mock(return_value=bars)
    monkeypatch.setattr(fetcher.yf, "Ticker", ticker)
    monkeypatch.setattr(fetcher.yf, "download", download)
    app = create_app()
    app.extensions["fetcher"].cache = CacheManager(tmp_path / "prices")
    yield app
    ticker.assert_called_once_with(WINDOW["ticker"])
    download.assert_called_once_with(
        WINDOW["ticker"],
        start=WINDOW["start_date"],
        end="2022-12-31",  # exclusive at Yahoo: the day after end_date
        interval="1d",
        auto_adjust=True,
        progress=False,
    )


def test_optimize_response_carries_the_data_warning(gapped_daily_app):
    """Optimize used to discard the prepared quality report, so a grid search
    over data with a month missing looked like a clean run."""
    response = gapped_daily_app.test_client().post(
        "/api/strategies/optimize",
        json={
            **WINDOW,
            "strategy": "ma_crossover",
            "param_grid": {"short_window": [5, 10], "long_window": [30]},
        },
    )
    assert response.status_code == 200, response.json
    assert response.json["data"]["data_quality_warnings"] == [GAP_WARNING]


def test_heatmap_response_carries_the_data_warning(gapped_daily_app):
    response = gapped_daily_app.test_client().post(
        "/api/strategies/optimize/heatmap",
        json={
            **WINDOW,
            "strategy": "ma_crossover",
            "param1_name": "short_window",
            "param1_min": 5,
            "param1_max": 10,
            "param1_step": 5,
            "param2_name": "long_window",
            "param2_min": 30,
            "param2_max": 40,
            "param2_step": 10,
        },
    )
    assert response.status_code == 200, response.json
    assert response.json["data"]["data_quality_warnings"] == [GAP_WARNING]


@pytest.mark.parametrize("path", ["strategies/backtest", "strategies/batch-backtest"])
@pytest.mark.parametrize("bars,warned", [(65, True), (260, False)])
def test_run_shorter_than_the_indicator_window_says_so(path, bars, warned):
    """MA 50/200 on 65 bars returned 0 trades and 0% as if it had been tried."""
    app = create_app()
    index = pd.date_range("2023-01-02", periods=bars, freq="B", name="Date")
    data = pd.DataFrame(
        {"Open": 10.0, "High": 10.5, "Low": 9.5, "Close": 10.0, "Volume": 1000},
        index=index,
    )
    data["Close"] += [(i % 7) / 20 for i in range(bars)]
    app.extensions["fetcher"].fetch = Mock(return_value={"data": data, "metadata": {}})
    response = app.test_client().post(
        f"/api/{path}",
        json={
            "ticker": "SPY",
            "tickers": ["SPY"],
            "strategy": "ma_crossover",
            "start_date": str(index[0].date()),
            "end_date": str(index[-1].date()),
        },
    )
    result = response.get_json()["data"]
    if "results" in result:
        result = result["results"][0]
    text = " ".join(result["data_quality_warnings"])
    assert ("longest indicator window of 200" in text) == warned


def test_result_store_keeps_only_recent_runs():
    store = create_app().extensions["results_store"]
    for run in range(store.MAX_RESULTS + 5):
        store[run] = {}
    assert list(store) == list(range(5, store.MAX_RESULTS + 5))

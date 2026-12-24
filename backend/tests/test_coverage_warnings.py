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


def test_data_ending_early_is_reported():
    w = _coverage_warnings(_idx("2020-01-01", "2023-10-31"), "2020-01-01", "2024-12-31")
    assert len(w) == 1 and "Data ends 2023-10-31" in w[0] and "2024-12-31" in w[0]


def test_data_starting_late_is_reported():
    w = _coverage_warnings(_idx("2021-06-01", "2024-12-31"), "2020-01-01", "2024-12-31")
    assert len(w) == 1 and "Data starts 2021-06-01" in w[0]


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

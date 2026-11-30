from unittest.mock import patch

import pandas as pd
import pytest

from alphalab.api.routes import create_app


def _provider_bars():
    dates = pd.bdate_range("2023-01-02", periods=16)
    permutation = [8, 10, 4, 15, 7, 6, 2, 9, 13, 14, 0, 11, 12, 1, 5, 3]
    prices = [100 + idx for idx in permutation] + [200]
    return pd.DataFrame(
        {
            "Open": prices,
            "High": [p + 1 for p in prices],
            "Low": [p - 1 for p in prices],
            "Close": prices,
            "Volume": 1_000_000,
        },
        index=[dates[idx] for idx in permutation] + [dates[0]],
    )


def _backtest_request(ticker):
    return {
        "ticker": ticker,
        "strategy": "ma_crossover",
        "start_date": "2023-01-02",
        "end_date": "2023-01-24",
        "monte_carlo_runs": 0,
    }


def test_duplicate_correction_matches_canonical_benchmark():
    raw = _provider_bars()
    expected = raw[~raw.index.duplicated(keep="last")].sort_index()
    client = create_app().test_client()
    with (
        patch("alphalab.data.fetcher.yf.Ticker") as ticker,
        patch("alphalab.data.fetcher.yf.download", side_effect=[raw, expected]),
    ):
        ticker.return_value.info = {"regularMarketPrice": 100}
        dirty = client.post("/api/strategies/backtest", json=_backtest_request("AAPL"))
        clean = client.post("/api/strategies/backtest", json=_backtest_request("MSFT"))
    assert dirty.status_code == clean.status_code == 200, (dirty.json, clean.json)
    observed = dirty.json["data"]["benchmark"]["total_return_pct"]
    oracle = clean.json["data"]["benchmark"]["total_return_pct"]
    assert observed == oracle, (
        observed,
        oracle,
        dirty.json["data"]["data_quality_warnings"],
    )


def test_duplicate_warning_survives_fresh_and_cached_backtests():
    raw = _provider_bars()
    body = _backtest_request("GOOG")
    with (
        patch("alphalab.data.fetcher.yf.Ticker") as ticker,
        patch("alphalab.data.fetcher.yf.download", return_value=raw) as download,
    ):
        ticker.return_value.info = {"regularMarketPrice": 100}
        fresh = create_app().test_client().post("/api/strategies/backtest", json=body)
        cached = create_app().test_client().post("/api/strategies/backtest", json=body)
    assert fresh.status_code == cached.status_code == 200
    download.assert_called_once()
    warnings = [
        response.json["data"]["data_quality_warnings"] for response in (fresh, cached)
    ]
    assert warnings[0] == warnings[1]
    assert any("1 duplicate timestamp" in message for message in warnings[0])


@pytest.mark.parametrize("has_short_legacy_cache", [False, True])
def test_duplicate_only_download_does_not_pass_minimum(has_short_legacy_cache):
    raw = _provider_bars().iloc[:5].copy()
    raw.index = pd.DatetimeIndex(["2023-01-02"] * len(raw))
    app = create_app()
    if has_short_legacy_cache:
        app.extensions["fetcher"].cache.put(
            "NVDA", "1d", "2023-01-02", "2023-01-24", raw.tail(1)
        )
    client = app.test_client()
    with (
        patch("alphalab.data.fetcher.yf.Ticker") as ticker,
        patch("alphalab.data.fetcher.yf.download", return_value=raw),
    ):
        ticker.return_value.info = {"regularMarketPrice": 100}
        response = client.post(
            "/api/data/fetch",
            json={
                "tickers": ["NVDA"],
                "start_date": "2023-01-02",
                "end_date": "2023-01-24",
                "interval": "1d",
            },
        )
    assert response.status_code == 200
    assert "NVDA" not in response.json["data"], response.json
    assert len(response.json["errors"]) == 1

"""Tests for DataFetcher."""

import shutil
import sys
import os
from unittest.mock import patch, MagicMock

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.data.fetcher import (
    DataFetcher,
    DataFetchError,
    InvalidTickerError,
    InsufficientDataError,
)


def _mock_download(n=200):
    """Create a mock yfinance download result."""
    dates = pd.bdate_range("2023-01-01", periods=n)
    rng = np.random.RandomState(42)
    close = 150 + rng.randn(n).cumsum() * 0.5
    close = np.maximum(close, 50)
    high = close + rng.uniform(0, 3, n)
    low = close - rng.uniform(0, 3, n)
    opn = close + rng.uniform(-1, 1, n)
    high = np.maximum(high, np.maximum(opn, close))
    low = np.minimum(low, np.minimum(opn, close))
    volume = rng.randint(10_000_000, 100_000_000, n).astype(float)
    return pd.DataFrame(
        {"Open": opn, "High": high, "Low": low, "Close": close, "Volume": volume},
        index=dates,
    )


# Patch time.sleep globally for all tests in this module to avoid retry delays
@pytest.fixture(autouse=True)
def no_sleep():
    with patch("alphalab.data.fetcher.time.sleep"):
        yield


@pytest.fixture(autouse=True)
def clean_cache(tmp_path):
    """Provide a unique tmp cache dir per test via tmp_path."""
    yield tmp_path


class TestDataFetcher:
    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_fetch_returns_data(self, mock_ticker, mock_download, tmp_path):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_download.return_value = _mock_download()

        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"))
        result = fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")

        assert result["ticker"] == "AAPL"
        assert len(result["data"]) > 0
        assert "metadata" in result
        assert result["metadata"]["records"] > 0
        assert 0 <= result["metadata"]["quality_score"] <= 1

    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_invalid_ticker(self, mock_ticker, tmp_path):
        mock_ticker.return_value.info = {"regularMarketPrice": None}

        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"))
        with pytest.raises(InvalidTickerError):
            fetcher.fetch("XYZXYZ", "2023-01-01", "2023-12-31")

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_insufficient_data(self, mock_ticker, mock_download, tmp_path):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_download.return_value = _mock_download(n=3)

        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"))
        with pytest.raises(InsufficientDataError):
            fetcher.fetch("AAPL", "2023-01-01", "2023-01-05")

    def test_invalid_interval(self, tmp_path):
        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"))
        with pytest.raises(ValueError, match="Invalid interval"):
            fetcher.fetch("AAPL", "2023-01-01", "2023-12-31", interval="5m")

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_cache_hit(self, mock_ticker, mock_download, tmp_path):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_download.return_value = _mock_download()

        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"))
        result1 = fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")
        assert not result1["metadata"]["from_cache"]

        result2 = fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")
        assert result2["metadata"]["from_cache"]
        assert mock_download.call_count == 1

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_retry_on_failure(self, mock_ticker, mock_download, tmp_path):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_download.side_effect = [
            Exception("Network error"),
            Exception("Timeout"),
            _mock_download(),
        ]

        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"), max_retries=3)
        result = fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")
        assert len(result["data"]) > 0
        assert mock_download.call_count == 3

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_all_retries_fail(self, mock_ticker, mock_download, tmp_path):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_download.side_effect = Exception("Persistent failure")

        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"), max_retries=2)
        with pytest.raises(DataFetchError, match="Failed to download"):
            fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_fetch_multiple(self, mock_ticker, mock_download, tmp_path):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_download.return_value = _mock_download()

        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"))
        results = fetcher.fetch_multiple(["AAPL", "MSFT"], "2023-01-01", "2023-12-31")
        assert "AAPL" in results
        assert "MSFT" in results

    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_fetch_company_info(self, mock_ticker, tmp_path):
        mock_ticker.return_value.info = {
            "longName": "Apple Inc.",
            "sector": "Technology",
            "industry": "Consumer Electronics",
            "marketCap": 3000000000000,
            "currency": "USD",
            "exchange": "NMS",
            "regularMarketPrice": 150.0,
        }

        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"))
        info = fetcher.fetch_company_info("AAPL")
        assert info["name"] == "Apple Inc."
        assert info["sector"] == "Technology"

    @patch("alphalab.data.fetcher.yf.download", return_value=_mock_download())
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_lookup_failure_does_not_blacklist_ticker(
        self, mock_ticker, mock_download, tmp_path
    ):
        good = MagicMock()
        good.info = {"regularMarketPrice": 150}
        mock_ticker.side_effect = [TimeoutError("temporary outage"), good]
        fetcher = DataFetcher(cache_dir=str(tmp_path))
        with pytest.raises(DataFetchError):
            fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")
        assert (
            fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")["metadata"]["records"]
            == 200
        )
        mock_download.assert_called_once()

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_cache_preserves_quality_score(self, mock_ticker, mock_download, tmp_path):
        mock_ticker.return_value.info = {"regularMarketPrice": 150}
        bars = _mock_download()
        bars.iloc[0, bars.columns.get_loc("High")] = 0
        mock_download.return_value = bars
        fetcher = DataFetcher(cache_dir=str(tmp_path))
        original = fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")["metadata"]
        assert original["quality_score"] < 1
        cached = fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")["metadata"]
        assert cached == {**original, "from_cache": True}
        mock_download.assert_called_once()

    def test_missing_prices_lower_the_quality_score(self):
        """Bars without a close passed every check and scored 100%."""
        bars = _mock_download()
        full = DataFetcher._quality_check(bars, "AAPL")
        assert full == {"score": 1.0, "issues": []}
        bars.iloc[10:15, bars.columns.get_loc("Close")] = float("nan")
        report = DataFetcher._quality_check(bars, "AAPL")
        assert report["score"] < 1
        assert report["issues"] == ["5 rows with a missing price"]

    @patch("alphalab.data.fetcher.yf.download", return_value=_mock_download())
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_empty_lookup_does_not_blacklist_ticker(
        self, mock_ticker, mock_download, tmp_path
    ):
        empty, good = MagicMock(), MagicMock()
        empty.info = {}
        good.info = {"regularMarketPrice": 150}
        mock_ticker.side_effect = [empty, good]
        fetcher = DataFetcher(cache_dir=str(tmp_path))
        with pytest.raises(InvalidTickerError):
            fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")
        assert (
            fetcher.fetch("AAPL", "2023-01-01", "2023-12-31")["metadata"]["records"]
            == 200
        )
        mock_download.assert_called_once()

    @pytest.mark.parametrize(
        "end, interval, asked",
        [
            ("2024-12-31", "1d", "2025-01-01"),  # was missing its last day
            ("2024-12-31", "1wk", "2024-12-31"),
            ("2025-03-04", "1d", "2025-03-05"),
            ("2025-03-05", "1d", "2025-03-05"),  # today: its bar is not finished
            ("2025-12-31", "1d", "2025-03-05"),
        ],
    )
    @patch("alphalab.data.fetcher.yf.download")
    def test_last_requested_day_is_downloaded(
        self, download, end, interval, asked, tmp_path
    ):
        """Yahoo excludes the end date; the date filter and the UI include it."""
        download.return_value = _mock_download()
        fetcher = DataFetcher(cache_dir=str(tmp_path / "cache"))
        fetcher._validated_tickers.add("AAPL")
        now = pd.Timestamp("2025-03-05 11:00", tz="America/New_York")
        with patch("alphalab.data.fetcher.pd.Timestamp.now", return_value=now):
            fetcher.fetch("AAPL", "2023-01-01", end, interval)
        assert download.call_args.kwargs["end"] == asked


@pytest.mark.parametrize("size, clean", [(1e-14, True), (0.01, False)])
def test_rounding_of_adjusted_prices_is_not_bad_data(size, clean):
    """Yahoo's adjusted SPY has a close 3e-14 above the high of the day. That
    cost 10% of the quality score and gave a warning."""
    from alphalab.data.validator import DataValidator

    df = _mock_download()
    df.loc[df.index[5], ["Open", "High", "Close"]] = [150.0, 150.0, 150.0 + size * 150]
    df.loc[df.index[9], ["Open", "Low", "Close"]] = [150.0, 150.0, 150.0 - size * 150]
    df.loc[df.index[5], "Low"] = 149.0
    df.loc[df.index[9], "High"] = 151.0
    assert (DataFetcher._quality_check(df, "SPY")["score"] == 1.0) is clean
    cleaned, report = DataValidator().validate_and_clean(df, "SPY")
    assert (not [w for w in report.warnings if "Corrected" in w]) is clean
    assert (cleaned["High"] >= cleaned["Close"]).all()
    assert (cleaned["Low"] <= cleaned["Close"]).all()

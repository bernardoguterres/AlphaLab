"""Integration tests for the Flask API."""

import json
import sys
import os
from unittest.mock import patch, MagicMock

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.api.routes import create_app


@pytest.fixture(autouse=True)
def no_sleep():
    with patch("alphalab.data.fetcher.time.sleep"):
        yield


def _mock_download(n=300):
    dates = pd.bdate_range("2020-01-01", periods=n)
    rng = np.random.RandomState(42)
    close = 100 + rng.randn(n).cumsum() * 0.3
    close = np.maximum(close, 10)
    high = close + rng.uniform(0, 2, n)
    low = close - rng.uniform(0, 2, n)
    opn = close + rng.uniform(-0.5, 0.5, n)
    high = np.maximum(high, np.maximum(opn, close))
    low = np.minimum(low, np.minimum(opn, close))
    volume = rng.randint(1_000_000, 10_000_000, n).astype(float)
    return pd.DataFrame(
        {"Open": opn, "High": high, "Low": low, "Close": close, "Volume": volume},
        index=dates,
    )


@pytest.fixture
def client():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


class TestHealthEndpoint:
    def test_health(self, client):
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "ok"
        assert "version" in data


class TestDataEndpoints:
    def test_refresh_replaces_cached_data_only_after_success(self, client, tmp_path):
        from alphalab.data.fetcher import DataFetcher, DataFetchError

        fetcher = DataFetcher(cache_dir=str(tmp_path))
        fetcher._validated_tickers.add("AAPL")
        client.application.extensions["fetcher"] = fetcher
        request = {
            "tickers": ["AAPL"],
            "start_date": "2020-01-01",
            "end_date": "2020-12-31",
        }
        with patch.object(fetcher, "_download_with_retry") as download:
            download.side_effect = [
                _mock_download(n=60),
                _mock_download(n=61),
                DataFetchError("Provider unavailable"),
            ]
            refreshed = {**request, "force_refresh": True}
            for body, expected in [(request, 60), (request, 60), (refreshed, 61)]:
                response = client.post("/api/data/fetch", json=body)
                assert response.get_json()["data"]["AAPL"]["records"] == expected
            failed = client.post("/api/data/fetch", json=refreshed)
            assert failed.get_json()["errors"][0]["error"] == "Provider unavailable"
            response = client.post("/api/data/fetch", json=request)
            assert response.get_json()["data"]["AAPL"]["records"] == 61
            assert download.call_count == 3
            cached = client.get("/api/data/available").get_json()["data"][0]
            assert cached["start_date"] == request["start_date"]
            assert cached["end_date"] == request["end_date"]
            assert cached["actual_start_date"] == "2020-01-01"
            assert cached["actual_end_date"] == str(
                _mock_download(n=61).index[-1].date()
            )

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_fetch_data(self, mock_ticker, mock_dl, client):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_dl.return_value = _mock_download()

        resp = client.post(
            "/api/data/fetch",
            json={
                "tickers": ["AAPL"],
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "ok"
        assert "AAPL" in data["data"]

    def test_fetch_invalid_ticker_format(self, client):
        resp = client.post(
            "/api/data/fetch",
            json={
                "tickers": ["invalid_ticker_123"],
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 422

    def test_fetch_invalid_date(self, client):
        resp = client.post(
            "/api/data/fetch",
            json={
                "tickers": ["AAPL"],
                "start_date": "not-a-date",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 422

    def test_fetch_no_tickers(self, client):
        resp = client.post(
            "/api/data/fetch",
            json={
                "tickers": [],
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 422

    def test_fetch_too_many_tickers(self, client):
        resp = client.post(
            "/api/data/fetch",
            json={
                "tickers": [f"T{i}" for i in range(21)],
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 422

    def test_available_data(self, client):
        resp = client.get("/api/data/available")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "ok"


class TestBacktestEndpoints:
    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_run_backtest(self, mock_ticker, mock_dl, client):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_dl.return_value = _mock_download(500)

        resp = client.post(
            "/api/strategies/backtest",
            json={
                "ticker": "AAPL",
                "strategy": "ma_crossover",
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "initial_capital": 100000,
                "params": {"short_window": 20, "long_window": 50},
            },
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "ok"
        assert "backtest_id" in data["data"]
        assert "metrics" in data["data"]
        assert data["data"]["final_value"] > 0

    def test_backtest_invalid_strategy(self, client):
        resp = client.post(
            "/api/strategies/backtest",
            json={
                "ticker": "AAPL",
                "strategy": "nonexistent",
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 422

    def test_backtest_low_capital(self, client):
        resp = client.post(
            "/api/strategies/backtest",
            json={
                "ticker": "AAPL",
                "strategy": "ma_crossover",
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "initial_capital": 10,
            },
        )
        assert resp.status_code == 422

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_get_metrics_after_backtest(self, mock_ticker, mock_dl, client):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_dl.return_value = _mock_download(500)

        # Run backtest first
        resp = client.post(
            "/api/strategies/backtest",
            json={
                "ticker": "AAPL",
                "strategy": "ma_crossover",
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "params": {"short_window": 20, "long_window": 50},
            },
        )
        bt_id = resp.get_json()["data"]["backtest_id"]

        # Retrieve metrics
        resp2 = client.get(f"/api/metrics/{bt_id}")
        assert resp2.status_code == 200

    def test_get_metrics_not_found(self, client):
        resp = client.get("/api/metrics/nonexistent")
        assert resp.status_code == 404


class TestCompareEndpoint:
    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_compare_strategies(self, mock_ticker, mock_dl, client):
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_dl.return_value = _mock_download(500)

        resp = client.post(
            "/api/compare",
            json={
                "ticker": "AAPL",
                "strategies": ["ma_crossover", "rsi_mean_reversion"],
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert "ma_crossover" in data["data"]
        assert "rsi_mean_reversion" in data["data"]

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_compare_includes_equity_curve(self, mock_ticker, mock_dl, client):
        """Regression test for audit bug 3.9: /api/compare previously
        returned only {total_return_pct, metrics} per strategy, but
        OverlayEquityChart.tsx and CorrelationMatrix.tsx unconditionally
        call .equity_curve.map(...)/.equity_curve[i] on a field that didn't
        exist in the response, crashing the Compare page on any real
        multi-strategy comparison."""
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_dl.return_value = _mock_download(500)

        resp = client.post(
            "/api/compare",
            json={
                "ticker": "AAPL",
                "strategies": ["ma_crossover", "rsi_mean_reversion"],
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 200
        data = resp.get_json()["data"]

        for strat_name in ("ma_crossover", "rsi_mean_reversion"):
            result = data[strat_name]
            assert "equity_curve" in result
            assert len(result["equity_curve"]) > 0
            assert "date" in result["equity_curve"][0]
            assert "value" in result["equity_curve"][0]
            assert "benchmark" in result
            assert "equity_curve" in result["benchmark"]

    def test_compare_too_few_strategies(self, client):
        resp = client.post(
            "/api/compare",
            json={
                "ticker": "AAPL",
                "strategies": ["ma_crossover"],
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
            },
        )
        assert resp.status_code == 422

    RUN_SETTINGS = {
        "position_sizing": "equal_weight",
        "risk_settings": {
            "stop_loss_pct": 5.0,
            "take_profit_pct": 10.0,
            "max_position_size_pct": 75.0,
            "max_daily_loss_pct": 3.0,
            "max_open_positions": 5,
            "trailing_stop_enabled": False,
            "trailing_stop_pct": 3.0,
            "commission_per_trade": 0.0,
        },
        "drawdown_halt_enabled": False,
    }
    WINDOW = {"ticker": "AAPL", "start_date": "2020-01-01", "end_date": "2024-12-31"}
    STRATEGIES = ["rsi_simple", "bollinger_rsi_combo"]

    @staticmethod
    def _summary(result):
        return (
            result["total_return_pct"],
            result["total_trades"],
            result["metrics"]["risk"]["sharpe_ratio"],
            result["metrics"]["drawdown"]["max_drawdown_pct"],
        )

    def _compare_and_backtests(self, client, settings):
        compared = client.post(
            "/api/compare",
            json={**self.WINDOW, "strategies": self.STRATEGIES, **settings},
        )
        assert compared.status_code == 200
        singles = {
            s: client.post(
                "/api/strategies/backtest",
                json={**self.WINDOW, "strategy": s, **settings},
            )
            for s in self.STRATEGIES
        }
        assert all(r.status_code == 200 for r in singles.values())
        return compared.get_json()["data"], {
            s: r.get_json()["data"] for s, r in singles.items()
        }

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_compare_applies_run_settings_like_backtest(
        self, mock_ticker, mock_dl, client
    ):
        """Compare used to ignore risk and sizing settings and always run the
        engine defaults, so its numbers disagreed with a Backtest of the same
        strategy, ticker and window. With the same settings they must match."""
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_dl.return_value = _mock_download(500)

        compared, singles = self._compare_and_backtests(client, self.RUN_SETTINGS)
        for s in self.STRATEGIES:
            assert self._summary(compared[s]) == self._summary(singles[s])

    @patch("alphalab.data.fetcher.yf.download")
    @patch("alphalab.data.fetcher.yf.Ticker")
    def test_compare_without_settings_keeps_engine_defaults(
        self, mock_ticker, mock_dl, client
    ):
        """Omitting the new fields behaves as before: engine defaults, the
        same as a Backtest request that sends no risk settings."""
        mock_ticker.return_value.info = {"regularMarketPrice": 150.0}
        mock_dl.return_value = _mock_download(500)

        compared, singles = self._compare_and_backtests(client, {})
        for s in self.STRATEGIES:
            assert self._summary(compared[s]) == self._summary(singles[s])


class TestNotFound:
    def test_404(self, client):
        resp = client.get("/api/nonexistent")
        assert resp.status_code == 404
        data = resp.get_json()
        assert data["status"] == "error"

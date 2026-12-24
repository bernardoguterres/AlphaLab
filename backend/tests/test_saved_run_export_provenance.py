from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pandas as pd

from alphalab.api import helpers
from alphalab.api.blueprints import backtest
from alphalab.api.routes import create_app
from alphalab.data import fetcher
from alphalab.data.cache_manager import CacheManager


def test_saved_exports_keep_their_run_when_uuid_prefixes_match(monkeypatch, tmp_path):
    ids = [
        UUID("b1234567-0000-4000-8000-000000000001"),
        UUID("b1234567-0000-4000-8000-000000000002"),
    ]
    # Patch result IDs independently of Flask's request IDs.
    monkeypatch.setattr(backtest, "uuid", SimpleNamespace(uuid4=Mock(side_effect=ids)))

    class FixedExportTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2025, 1, 2, tzinfo=tz)

    monkeypatch.setattr(helpers, "datetime", FixedExportTime)
    monkeypatch.setattr(backtest, "datetime", FixedExportTime)

    def synthetic_download(ticker, *, start, end, interval, **kwargs):
        assert (start, end, interval) == {
            # Yahoo excludes the end: the day after the requested one.
            "SPY": ("2023-01-02", "2023-12-30", "1d"),
            "QQQ": ("2024-01-01", "2024-12-30", "1wk"),
        }[ticker]
        dates = pd.date_range(start, end, freq="B" if interval == "1d" else "W-MON")
        level = 100 if ticker == "SPY" else 220
        close = pd.Series(
            [level + (i % 7) * 0.5 + i * 0.13 for i in range(len(dates))],
            index=dates,
        )
        return pd.DataFrame(
            {
                "Open": close - 0.25,
                "High": close + 0.25,
                "Low": close - 0.5,
                "Close": close,
                "Volume": 1000,
            }
        )

    download = Mock(side_effect=synthetic_download)
    monkeypatch.setattr(fetcher.yf, "download", download)
    monkeypatch.setattr(
        fetcher.yf, "Ticker", Mock(return_value=Mock(info={"regularMarketPrice": 100}))
    )
    app = create_app()
    app.extensions["fetcher"].cache = CacheManager(tmp_path / "prices")
    client = app.test_client()

    def export(backtest_id, from_client=client):
        return from_client.post(
            "/api/strategies/export", json={"backtest_id": backtest_id}
        )

    saved = []
    cases = [
        ("SPY", "2023-01-02", "2023-12-29", "1d", "1Day", 11),
        ("QQQ", "2024-01-01", "2024-12-30", "1wk", "1Week", 19),
    ]
    for ticker, start, end, interval, timeframe, commission in cases:
        body = {
            "ticker": ticker,
            "start_date": start,
            "end_date": end,
            "interval": interval,
            "strategy": "ma_crossover",
            "initial_capital": 10_000,
            "params": {
                "short_window": 2,
                "long_window": 5,
                "volume_confirmation": False,
            },
            "risk_settings": {
                "max_position_size_pct": commission,
                "stop_loss_pct": 5,
                "take_profit_pct": 15,
                "commission_per_trade": commission,
            },
            "drawdown_halt_enabled": False,
        }
        run = client.post("/api/strategies/backtest", json=body)
        assert run.status_code == 200, run.json
        result = run.json["data"]
        backtest_id = result["backtest_id"]
        first_export = export(backtest_id)
        assert first_export.status_code == 200, first_export.json
        payload = first_export.json
        assert payload["ticker"] == ticker
        assert payload["timeframe"] == timeframe
        assert payload["metadata"]["backtest_id"] == backtest_id
        assert payload["metadata"]["backtest_period"] == {"start": start, "end": end}
        assert payload["metadata"]["performance"]["total_return_pct"] == round(
            result["total_return_pct"], 2
        )
        assert payload["risk"]["commission_per_trade"] == commission
        assert payload["risk"]["max_position_size_pct"] == commission
        saved.append((backtest_id, first_export))

    rejected = client.post("/api/strategies/backtest", json={**body, "interval": "bad"})
    assert rejected.status_code == 422, rejected.json
    assert download.call_count == 2

    restarted = create_app().test_client()
    for backtest_id, first_export in saved:
        later_export = export(backtest_id)
        assert later_export.status_code == 200, later_export.json
        assert later_export.json == first_export.json
        assert (
            later_export.headers["Content-Disposition"]
            == first_export.headers["Content-Disposition"]
        )
        assert later_export.headers["X-Backtest-Id"] == backtest_id
        assert export(backtest_id, restarted).status_code == 404

    assert [backtest_id for backtest_id, _ in saved] == [str(run_id) for run_id in ids]

    # An existing short ID remains usable when the server still has its result.
    legacy_id = "b1234567"
    results_store = app.extensions["results_store"]
    results_store[legacy_id] = results_store[saved[0][0]]
    legacy_export = export(legacy_id)
    assert legacy_export.status_code == 200, legacy_export.json
    assert legacy_export.json["ticker"] == "SPY"
    assert legacy_export.headers["X-Backtest-Id"] == legacy_id

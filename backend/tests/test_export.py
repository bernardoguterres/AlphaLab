"""Tests for strategy export functionality."""

import json
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.api.routes import _build_export_json, _translate_params_for_export

# Import schema validator if available
try:
    from strategy_schema import StrategyExportSchema
    from pydantic import ValidationError
except ImportError:
    StrategyExportSchema = None


class TestStrategyExport:
    """Tests for strategy export to AlphaLive."""

    def test_export_with_risk_settings_included(self):
        """Test that custom risk settings are included in export."""
        config = {"app": {"version": "0.1.0"}}

        custom_risk = {
            "stop_loss_pct": 3.0,
            "take_profit_pct": 10.0,
            "max_position_size_pct": 15.0,
            "max_daily_loss_pct": 5.0,
            "max_open_positions": 3,
            "trailing_stop_enabled": True,
            "trailing_stop_pct": 2.0,
            "commission_per_trade": 1.0,
        }

        export = _build_export_json(
            backtest_id="test_123",
            ticker="AAPL",
            strategy_name="rsi_mean_reversion",
            params={"rsi_period": 14, "oversold": 30, "overbought": 70},
            start_date="2020-01-01",
            end_date="2024-12-31",
            initial_capital=100000,
            results={
                "total_return_pct": 15.0,
                "total_trades": 20,
                "metrics": {
                    "risk": {
                        "sharpe_ratio": 1.2,
                        "sortino_ratio": 1.5,
                        "calmar_ratio": 1.8,
                    },
                    "drawdown": {"max_drawdown_pct": -10.0},
                    "trades": {"win_rate": 0.55, "profit_factor": 1.5},
                },
            },
            config=config,
            risk_settings=custom_risk,
        )

        # Verify custom risk settings are used
        assert export["risk"]["stop_loss_pct"] == 3.0
        assert export["risk"]["take_profit_pct"] == 10.0
        assert export["risk"]["max_position_size_pct"] == 15.0
        assert export["risk"]["trailing_stop_enabled"] is True
        assert export["risk"]["trailing_stop_pct"] == 2.0
        assert export["risk"]["commission_per_trade"] == 1.0

    def test_export_with_each_strategy_type(self):
        """Test export with different strategy types.

        Expected parameters reflect the export-mapping translation
        (_translate_params_for_export): ma_crossover's short_window/
        long_window become fast_period/slow_period, momentum_breakout's
        volume_surge_pct (a percentage) becomes surge_pct (a ratio, /100),
        and every strategy gets a strategy_type discriminator injected.
        """
        config = {"app": {"version": "0.1.0"}}

        strategies = [
            (
                "ma_crossover",
                {"short_window": 50, "long_window": 200},
                {
                    "fast_period": 50,
                    "slow_period": 200,
                    "strategy_type": "ma_crossover",
                },
            ),
            (
                "rsi_mean_reversion",
                {"rsi_period": 14, "oversold": 30, "overbought": 70},
                {
                    "rsi_period": 14,
                    "oversold": 30,
                    "overbought": 70,
                    "strategy_type": "rsi_mean_reversion",
                },
            ),
            (
                "momentum_breakout",
                {"lookback": 20, "volume_surge_pct": 150},
                {
                    "lookback": 20,
                    "surge_pct": 1.5,
                    "strategy_type": "momentum_breakout",
                },
            ),
        ]

        for strategy_name, params, expected_params in strategies:
            export = _build_export_json(
                backtest_id="test_123",
                ticker="AAPL",
                strategy_name=strategy_name,
                params=params,
                start_date="2020-01-01",
                end_date="2024-12-31",
                initial_capital=100000,
                results={
                    "total_return_pct": 20.0,
                    "total_trades": 15,
                    "metrics": {
                        "risk": {
                            "sharpe_ratio": 1.3,
                            "sortino_ratio": 1.6,
                            "calmar_ratio": 1.9,
                        },
                        "drawdown": {"max_drawdown_pct": -12.0},
                        "trades": {"win_rate": 0.58, "profit_factor": 1.6},
                    },
                },
                config=config,
            )

            assert export["strategy"]["name"] == strategy_name
            assert export["strategy"]["parameters"] == expected_params

    def test_performance_metrics_in_metadata(self):
        """Test that performance metrics are included in metadata."""
        config = {"app": {"version": "0.1.0"}}

        export = _build_export_json(
            backtest_id="test_123",
            ticker="AAPL",
            strategy_name="ma_crossover",
            params={"short_window": 50, "long_window": 200},
            start_date="2020-01-01",
            end_date="2024-12-31",
            initial_capital=100000,
            results={
                "total_return_pct": 35.5,
                "total_trades": 12,
                "metrics": {
                    "risk": {
                        "sharpe_ratio": 1.8,
                        "sortino_ratio": 2.1,
                        "calmar_ratio": 2.5,
                    },
                    "drawdown": {"max_drawdown_pct": -12.5},
                    "trades": {"win_rate": 0.65, "profit_factor": 2.2},
                },
            },
            config=config,
        )

        perf = export["metadata"]["performance"]
        assert perf["sharpe_ratio"] == 1.8
        assert perf["total_return_pct"] == 35.5
        assert perf["max_drawdown_pct"] == -12.5
        assert perf["win_rate_pct"] == 65.0
        assert perf["profit_factor"] == 2.2
        assert perf["total_trades"] == 12


class TestExportRegressionGroup1:
    """Regression tests for the 2026-07-13 audit's Group 1 cross-repo
    export-contract bugs (see testing/reports/Alpha_Pipeline_Integrated_Audit_2026-07-13.md
    §6, blockers 5/6/10/11).
    """

    @staticmethod
    def _base_results(max_drawdown_pct: float = -9.0) -> dict:
        return {
            "total_return_pct": 20.0,
            "total_trades": 15,
            "metrics": {
                "risk": {
                    "sharpe_ratio": 1.3,
                    "sortino_ratio": 1.6,
                    "calmar_ratio": 1.9,
                },
                "drawdown": {"max_drawdown_pct": max_drawdown_pct},
                "trades": {"win_rate": 0.58, "profit_factor": 1.6},
            },
        }

    @pytest.mark.skipif(
        StrategyExportSchema is None, reason="StrategyExportSchema not available"
    )
    def test_vwap_reversion_rejects_1week_timeframe(self):
        """Regression: validate_timeframe_compatibility only excluded
        timeframe == "1Day" for vwap_reversion, a leftover from when the
        Literal only had 3 possible values (1Day/1Hour/15Min). When 1Week
        was added to support greenblatt_weekly, this check was never
        updated, so a vwap_reversion + 1Week config silently passed
        validation despite the error message itself claiming only
        1Hour/15Min are valid. Now checks an allow-list instead."""
        config = {"app": {"version": "0.1.0"}}
        export = _build_export_json(
            backtest_id="test_vwap_1week",
            ticker="AAPL",
            strategy_name="vwap_reversion",
            params={
                "vwap_period": 20,
                "deviation_threshold": 2.0,
                "rsi_period": 14,
                "oversold": 30,
                "overbought": 70,
            },
            start_date="2020-01-01",
            end_date="2024-12-31",
            initial_capital=100000,
            results=self._base_results(),
            config=config,
            interval="1wk",
        )
        assert export["timeframe"] == "1Week"

        with pytest.raises(ValidationError, match="intraday"):
            StrategyExportSchema.model_validate(export)


def test_extreme_but_valid_ratios_do_not_block_export():
    """Regression (2026-10): a real UI backtest (mostly in cash, 4% hurdle)
    reported Sharpe -42.15 / Sortino -15.05 and the export was rejected by
    a +/-10 schema bound on informational metrics."""
    from strategy_schema import PerformanceMetrics as ExportPerformance

    ExportPerformance(
        sharpe_ratio=-42.15,
        sortino_ratio=-15.05,
        total_return_pct=-0.03,
        max_drawdown_pct=-0.18,
        win_rate_pct=0.0,
        profit_factor=0.0,
        total_trades=1,
        calmar_ratio=-0.06,
    )


def test_export_with_bear_market_filter():
    """Test that bear_market_filter is passed through to execution config."""
    config = {"app": {"version": "0.1.0"}}
    export = _build_export_json(
        backtest_id="test_bm",
        ticker="AAPL",
        strategy_name="ma_crossover",
        params={
            "short_window": 50,
            "long_window": 200,
            "bear_market_filter": False,
        },
        start_date="2020-01-01",
        end_date="2024-12-31",
        initial_capital=100000,
        results={"metrics": {}},
        config=config,
    )
    assert export["execution"]["bear_market_filter"] is False

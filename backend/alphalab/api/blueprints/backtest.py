"""Strategy backtest, optimize, compare, and export endpoints."""

import json
import os
import sys
import time
import uuid
from datetime import datetime
from fractions import Fraction

from flask import Blueprint, Response, current_app, jsonify
from pydantic import ValidationError

from ..helpers import (
    _INTERVAL_TO_TIMEFRAME,
    _build_export_json,
    _coverage_warnings,
    _fetch_and_prepare,
    json_body,
)
from ..validators import (
    BacktestRequest,
    BatchBacktestRequest,
    CompareRequest,
    ExportStrategyRequest,
    HeatmapRequest,
    OptimizeRequest,
)
from ...backtest.engine import BacktestEngine
from ...backtest.metrics import PerformanceMetrics
from ...backtest.parameter_optimizer import ParameterOptimizer
from ...data.fetcher import DataFetchError
from ...strategies.implementations import (
    BollingerBreakout,
    BollingerRSICombo,
    GreenblattWeekly,
    MomentumBreakout,
    MovingAverageCrossover,
    RSIMeanReversion,
    RSISimple,
    TrendAdaptiveRSI,
    VWAPReversion,
)
from ...utils.config import load_config
from ...utils.logger import setup_logger

logger = setup_logger("alphalab.api.backtest")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))
try:
    from strategy_schema import StrategyExportSchema
except ImportError:
    StrategyExportSchema = None

STRATEGY_MAP = {
    "ma_crossover": MovingAverageCrossover,
    "rsi_mean_reversion": RSIMeanReversion,
    "rsi_simple": RSISimple,
    "momentum_breakout": MomentumBreakout,
    "bollinger_breakout": BollingerBreakout,
    "vwap_reversion": VWAPReversion,
    "bollinger_rsi_combo": BollingerRSICombo,
    "trend_adaptive_rsi": TrendAdaptiveRSI,
    "greenblatt_weekly": GreenblattWeekly,
}

# Strategies that require a non-daily bar interval when the caller doesn't
# explicitly specify one. GreenblattWeekly is designed to run on weekly bars
# and has no internal daily->weekly resampling of its own.
_DEFAULT_INTERVAL_BY_STRATEGY = {
    "greenblatt_weekly": "1wk",
}


def _resolve_interval(strategy_name: str, requested_interval: str | None) -> str:
    """Resolve the bar interval to fetch for a backtest.

    Args:
        strategy_name: Strategy identifier (e.g. "greenblatt_weekly")
        requested_interval: Interval explicitly requested by the caller, if any

    Returns:
        "1d", "1wk", or "1mo"
    """
    if requested_interval is not None:
        return requested_interval
    return _DEFAULT_INTERVAL_BY_STRATEGY.get(strategy_name, "1d")


def _resolve_strategy_or_400(strategy_name: str):
    """Look up a strategy class by name.

    Returns (strategy_cls, None) on success, or (None, error_response) where
    error_response is a ready-to-return (jsonify(...), 400) tuple.
    """
    strategy_cls = STRATEGY_MAP.get(strategy_name)
    if not strategy_cls:
        return None, (
            jsonify(
                {"status": "error", "message": f"Unknown strategy: {strategy_name}"}
            ),
            400,
        )
    return strategy_cls, None


def _build_strategy_or_400(strategy_cls, params: dict | None):
    """Instantiate a strategy, turning invalid parameters into a 400.

    Returns (strategy, None) on success, or (None, error_response).
    """
    try:
        return strategy_cls(params or {}), None
    except (ValueError, TypeError) as e:
        return None, (
            jsonify(
                {"status": "error", "message": f"Invalid strategy parameters: {e}"}
            ),
            400,
        )


backtest_bp = Blueprint("backtest", __name__)


@backtest_bp.route("/api/strategies/backtest", methods=["POST"])
def run_backtest():
    fetcher = current_app.extensions["fetcher"]
    results_store = current_app.extensions["results_store"]
    body = BacktestRequest(**json_body())
    interval = _resolve_interval(body.strategy, body.interval)

    strategy_cls, err = _resolve_strategy_or_400(body.strategy)
    if err:
        return err

    strategy, err = _build_strategy_or_400(strategy_cls, body.params)
    if err:
        return err

    featured, report, err = _fetch_and_prepare(
        fetcher, body.ticker, body.start_date, body.end_date, interval
    )
    if err:
        return err

    engine = BacktestEngine()
    results = engine.run_backtest(
        strategy=strategy,
        data=featured,
        initial_capital=body.initial_capital,
        start_date=body.start_date,
        end_date=body.end_date,
        monte_carlo_runs=body.monte_carlo_runs,
        monte_carlo_seed=body.monte_carlo_seed,
        monte_carlo_block_length=body.monte_carlo_block_length,
        **body.engine_options(),
    )

    if results.failure_reason:
        return jsonify({"status": "error", "message": results.failure_reason}), 422

    metrics_calc = PerformanceMetrics()
    metrics = metrics_calc.calculate_all(
        results.equity_curve,
        results.trades,
        results.benchmark.get("equity_curve") if results.benchmark else None,
    )
    results.metrics = metrics

    result_id = str(uuid.uuid4())
    results_store[result_id] = {
        "results": results.to_dict(),
        "request": {
            "ticker": body.ticker,
            "strategy": body.strategy,
            "start_date": body.start_date,
            "end_date": body.end_date,
            "initial_capital": body.initial_capital,
            # EFFECTIVE parameters (defaults filled by the strategy class),
            # not the raw request: the export must carry what was simulated,
            # never leave a gap for AlphaLive's own (different) defaults.
            "params": dict(strategy.params),
            "position_sizing": body.position_sizing,
            "risk_settings": (
                body.risk_settings.model_dump() if body.risk_settings else None
            ),
            "interval": interval,
            "max_drawdown_pct": body.max_drawdown_pct,
        },
    }

    response = results.to_dict()
    response["backtest_id"] = result_id
    response["data_quality_warnings"] = [
        *report.warnings,
        *strategy.data_warnings(featured),
    ]
    response["data_quality_notes"] = getattr(report, "notes", [])
    return jsonify({"status": "ok", "data": response})


@backtest_bp.route("/api/strategies/optimize", methods=["POST"])
def optimize_strategy():
    """Optimize strategy parameters with optional walk-forward validation."""
    fetcher = current_app.extensions["fetcher"]
    body = OptimizeRequest(**json_body())

    interval = _resolve_interval(body.strategy, body.interval)
    featured, report, err = _fetch_and_prepare(
        fetcher, body.ticker, body.start_date, body.end_date, interval
    )
    if err:
        return err

    strategy_cls, err = _resolve_strategy_or_400(body.strategy)
    if err:
        return err

    param_optimizer = ParameterOptimizer()
    engine = BacktestEngine()
    metrics_calc = PerformanceMetrics()

    try:
        # Keep computed features and bound the data before walk-forward splits it.
        window = engine._filter_dates(featured, body.start_date, body.end_date)
        result = param_optimizer.grid_search(
            strategy_class=strategy_cls,
            data=window,
            param_grid=body.param_grid,
            initial_capital=body.initial_capital,
            engine=engine,
            metrics_calc=metrics_calc,
            backtest_options=body.engine_options(),
            optimization_target=body.optimization_target,
            walk_forward=body.walk_forward,
            n_folds=body.n_folds,
        )
        # Same data warnings a single backtest shows (coverage, gaps): every
        # combination ran on these bars.
        result["data_quality_warnings"] = report.warnings
        return jsonify({"status": "ok", "data": result})
    except ValueError as e:
        return jsonify({"status": "error", "message": str(e)}), 400
    except Exception as e:
        logger.exception("Parameter optimization failed")
        return jsonify({"status": "error", "message": str(e)}), 500


def _heatmap_axis(minimum, maximum, step):
    # Fraction preserves decimal step boundaries and exact integer params.
    start, stop, increment = (
        Fraction(str(value)) for value in (minimum, maximum, step)
    )
    if increment <= 0 or stop < start:
        raise ValueError("Heatmap axes require a positive step and max >= min")
    return start, increment, (stop - start) // increment + 1


def _heatmap_values(axis):
    start, step, count = axis
    values = (start + i * step for i in range(count))
    return [int(value) if value.denominator == 1 else float(value) for value in values]


@backtest_bp.route("/api/strategies/optimize/heatmap", methods=["POST"])
def parameter_heatmap():
    """Generate 2D parameter heatmap for visualization."""
    body = HeatmapRequest(**json_body())
    if body.param1_name == body.param2_name:
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Choose different parameters for the heatmap axes",
                }
            ),
            400,
        )
    try:
        axis1 = _heatmap_axis(body.param1_min, body.param1_max, body.param1_step)
        axis2 = _heatmap_axis(body.param2_min, body.param2_max, body.param2_step)
    except ValueError as e:
        return jsonify({"status": "error", "message": str(e)}), 400

    if axis1[2] * axis2[2] > 400:
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Heatmap grid too large (max 400 cells). Use larger step sizes.",
                }
            ),
            400,
        )

    fetcher = current_app.extensions["fetcher"]
    interval = _resolve_interval(body.strategy, body.interval)
    featured, report, err = _fetch_and_prepare(
        fetcher, body.ticker, body.start_date, body.end_date, interval
    )
    if err:
        return err

    strategy_cls, err = _resolve_strategy_or_400(body.strategy)
    if err:
        return err

    param_optimizer = ParameterOptimizer()
    engine = BacktestEngine()
    metrics_calc = PerformanceMetrics()

    try:
        result = param_optimizer.generate_heatmap(
            strategy_class=strategy_cls,
            data=engine._filter_dates(featured, body.start_date, body.end_date),
            param1_name=body.param1_name,
            param1_values=_heatmap_values(axis1),
            param2_name=body.param2_name,
            param2_values=_heatmap_values(axis2),
            fixed_params=body.fixed_params or {},
            initial_capital=body.initial_capital,
            engine=engine,
            metrics_calc=metrics_calc,
            backtest_options=body.engine_options(),
        )
        result["data_quality_warnings"] = report.warnings
        return jsonify({"status": "ok", "data": result})
    except ValueError as e:
        return jsonify({"status": "error", "message": str(e)}), 400
    except Exception as e:
        logger.exception("Heatmap generation failed")
        return jsonify({"status": "error", "message": str(e)}), 500


@backtest_bp.route("/api/metrics/<backtest_id>")
def get_metrics(backtest_id):
    results_store = current_app.extensions["results_store"]
    stored = results_store.get(backtest_id)
    if not stored:
        return jsonify({"status": "error", "message": "Backtest not found"}), 404
    return jsonify({"status": "ok", "data": stored.get("results", stored)})


@backtest_bp.route("/api/compare", methods=["POST"])
def compare_strategies():
    fetcher = current_app.extensions["fetcher"]
    body = CompareRequest(**json_body())

    engine = BacktestEngine()
    metrics_calc = PerformanceMetrics()
    comparison = {}
    prepared_by_interval = {}
    engine_options = body.engine_options()

    for strat_name in body.strategies:
        cls = STRATEGY_MAP.get(strat_name)
        if not cls:
            comparison[strat_name] = {"error": f"Unknown strategy: {strat_name}"}
            continue

        interval = _resolve_interval(strat_name, body.interval)
        if interval not in prepared_by_interval:
            featured, report, err = _fetch_and_prepare(
                fetcher, body.ticker, body.start_date, body.end_date, interval
            )
            if err:
                return err
            prepared_by_interval[interval] = featured, report

        featured, report = prepared_by_interval[interval]
        strategy = cls()
        results = engine.run_backtest(
            strategy=strategy,
            data=featured,
            initial_capital=body.initial_capital,
            start_date=body.start_date,
            end_date=body.end_date,
            **engine_options,
        )
        if results.failure_reason:
            comparison[strat_name] = {"error": results.failure_reason}
            continue
        metrics = metrics_calc.calculate_all(
            results.equity_curve,
            results.trades,
            results.benchmark.get("equity_curve") if results.benchmark else None,
        )
        results.metrics = metrics
        # Bug 3.9: previously only {total_return_pct, metrics} - but
        # OverlayEquityChart.tsx and CorrelationMatrix.tsx (and Compare.tsx
        # itself) unconditionally read .equity_curve (and
        # .benchmark.equity_curve) on every result, which didn't exist in
        # this trimmed response and crashed the Compare page on any real
        # multi-strategy comparison. Use the same full to_dict() shape the
        # single-strategy /api/strategies/backtest endpoint already returns
        # (frontend's BacktestResult type already expects this shape).
        comparison[strat_name] = {
            **results.to_dict(),
            "ticker": body.ticker,
            "interval": interval,
            "data_quality_warnings": [
                *report.warnings,
                *strategy.data_warnings(featured),
            ],
        }

    return jsonify({"status": "ok", "data": comparison})


@backtest_bp.route("/api/strategies/batch-backtest", methods=["POST"])
def batch_backtest():
    """Run backtests across multiple tickers with the same strategy."""
    fetcher = current_app.extensions["fetcher"]
    body = BatchBacktestRequest(**json_body())
    interval = _resolve_interval(body.strategy, body.interval)

    start_time = time.time()
    from ...data.validator import DataValidator
    from ...data.processor import FeatureEngineer

    validator = DataValidator()
    processor = FeatureEngineer()
    engine = BacktestEngine()
    metrics_calc = PerformanceMetrics()

    strategy_cls, err = _resolve_strategy_or_400(body.strategy)
    if err:
        return err

    _, err = _build_strategy_or_400(strategy_cls, body.params)
    if err:
        return err

    results = []
    errors = []
    engine_options = body.engine_options()

    for ticker in body.tickers:
        try:
            raw = fetcher.fetch(ticker, body.start_date, body.end_date, interval)

            if not raw.get("metadata", {}).get("from_cache", False):
                time.sleep(0.5)

            cleaned, report = validator.validate_and_clean(raw["data"], ticker)
            if not report.is_acceptable:
                errors.append(
                    {
                        "ticker": ticker,
                        "error": f"Data quality too low ({report.confidence:.2f})",
                    }
                )
                continue

            featured = processor.process(cleaned)
            featured.attrs["ticker"] = ticker
            featured.attrs["interval"] = interval

            strategy = strategy_cls(body.params or {})
            backtest_result = engine.run_backtest(
                strategy=strategy,
                data=featured,
                initial_capital=body.initial_capital,
                start_date=body.start_date,
                end_date=body.end_date,
                monte_carlo_runs=0,
                **engine_options,
            )
            if backtest_result.failure_reason:
                errors.append(
                    {"ticker": ticker, "error": backtest_result.failure_reason}
                )
                continue
            metrics = metrics_calc.calculate_all(
                backtest_result.equity_curve,
                backtest_result.trades,
                (
                    backtest_result.benchmark.get("equity_curve")
                    if backtest_result.benchmark
                    else None
                ),
            )

            results.append(
                {
                    "ticker": ticker,
                    "total_return_pct": backtest_result.total_return_pct,
                    "sharpe_ratio": metrics["risk"]["sharpe_ratio"],
                    "max_drawdown_pct": metrics["drawdown"]["max_drawdown_pct"],
                    "win_rate": metrics["trades"]["win_rate"],
                    "total_trades": metrics["trades"]["total_trades"],
                    "final_value": backtest_result.final_value,
                    "data_quality_warnings": [
                        *report.warnings,
                        *_coverage_warnings(
                            cleaned.index, body.start_date, body.end_date, interval
                        ),
                        *strategy.data_warnings(featured),
                    ],
                    "metrics": metrics,
                }
            )

        except DataFetchError as e:
            errors.append({"ticker": ticker, "error": str(e)})
        except Exception as e:
            logger.exception("Batch backtest failed for %s", ticker)
            errors.append({"ticker": ticker, "error": str(e)})

    results.sort(key=lambda x: x["sharpe_ratio"], reverse=True)

    total_runtime = time.time() - start_time
    num_profitable = sum(1 for r in results if r["total_return_pct"] > 0)
    avg_sharpe = (
        sum(r["sharpe_ratio"] for r in results) / len(results) if results else 0
    )
    best_ticker = results[0] if results else None
    worst_ticker = results[-1] if results else None

    batch_summary = {
        "total_tickers": len(body.tickers),
        "successful": len(results),
        "failed": len(errors),
        "profitable_count": num_profitable,
        "profitable_pct": (num_profitable / len(results) * 100) if results else 0,
        "avg_sharpe_ratio": round(avg_sharpe, 2),
        "best_ticker": best_ticker["ticker"] if best_ticker else None,
        "best_sharpe": round(best_ticker["sharpe_ratio"], 2) if best_ticker else None,
        "worst_ticker": worst_ticker["ticker"] if worst_ticker else None,
        "worst_sharpe": (
            round(worst_ticker["sharpe_ratio"], 2) if worst_ticker else None
        ),
        "runtime_seconds": round(total_runtime, 1),
    }

    return jsonify(
        {
            "status": "ok",
            "data": {
                "results": results,
                "batch_summary": batch_summary,
                "errors": errors,
            },
        }
    )


@backtest_bp.route("/api/strategies/export", methods=["POST"])
def export_strategy():
    """Export a strategy config for AlphaLive."""
    results_store = current_app.extensions["results_store"]
    body = ExportStrategyRequest(**json_body())

    stored = results_store.get(body.backtest_id)
    if not stored:
        return (
            jsonify(
                {"status": "error", "message": f"Backtest {body.backtest_id} not found"}
            ),
            404,
        )

    results = stored["results"]
    req = stored["request"]

    if req["strategy"] == "vwap_reversion":
        return (
            jsonify(
                {
                    "status": "error",
                    "message": (
                        "vwap_reversion cannot be exported: it requires an intraday "
                        "timeframe (1Hour/15Min), but AlphaLab's data layer can only "
                        "fetch 1Day/1Week/1Month bars, so no export could ever satisfy "
                        "AlphaLive's own intraday validation. Backtesting vwap_reversion "
                        "is still supported; exporting it to AlphaLive is not."
                    ),
                }
            ),
            422,
        )

    if req["strategy"] == "rsi_simple":
        return (
            jsonify(
                {
                    "status": "error",
                    "message": (
                        "rsi_simple cannot be exported: it is a research/testing "
                        "strategy only. AlphaLive has no 'rsi_simple' entry in its "
                        "StrategyName schema (alphalive/strategy_schema.py) and "
                        "would reject the export as an unknown strategy type. "
                        "Backtesting rsi_simple is still supported; use "
                        "rsi_mean_reversion if you need a deployable RSI strategy."
                    ),
                }
            ),
            422,
        )

    if not req.get("risk_settings"):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": (
                        "This backtest ran without explicit risk settings, so it "
                        "simulated no stop-loss/take-profit and the engine's 20% "
                        "position cap. Exporting it would hand AlphaLive risk "
                        "parameters (stop-loss, take-profit, position size) that "
                        "were never backtested. Re-run the backtest with the risk "
                        "settings you intend to deploy, then export."
                    ),
                }
            ),
            422,
        )

    if req.get("position_sizing", "equal_weight") != "equal_weight":
        return (
            jsonify(
                {
                    "status": "error",
                    "message": (
                        f"This backtest used {req.get('position_sizing')!r} sizing. "
                        "AlphaLive always sizes a position at max_position_size_pct "
                        "of equity (equal_weight), so the exported strategy would "
                        "trade a different size from the one backtested. Re-run "
                        "with equal_weight sizing to export."
                    ),
                }
            ),
            422,
        )

    # AlphaLive trades daily and weekly bars only (bug B7: a monthly backtest
    # used to be exported as timeframe 1Day, so live would re-evaluate a
    # monthly strategy every day).
    interval = req.get("interval", "1d")
    if req["strategy"] == "greenblatt_weekly" and interval != "1wk":
        return (
            jsonify(
                {
                    "status": "error",
                    "message": (
                        "Greenblatt Weekly requires weekly bars for AlphaLive export. "
                        "Re-run on weekly bars so the minimum hold uses the same units."
                    ),
                }
            ),
            422,
        )
    if interval not in _INTERVAL_TO_TIMEFRAME:
        return (
            jsonify(
                {
                    "status": "error",
                    "message": (
                        f"This backtest ran on {interval} bars, which AlphaLive "
                        "cannot trade (supported: "
                        f"{', '.join(sorted(_INTERVAL_TO_TIMEFRAME))}). Re-run it "
                        "on daily or weekly bars to export."
                    ),
                }
            ),
            422,
        )

    # Effective halt threshold the backtest simulated (None = disabled). A
    # stored result without the key predates this record; treat it as halted.
    halt_pct = (results.get("drawdown_halt") or {}).get("threshold_pct", "unknown")
    if halt_pct is not None:
        return (
            jsonify(
                {
                    "status": "error",
                    "message": (
                        f"This backtest simulated a {halt_pct}% drawdown halt: "
                        "once the strategy's own simulated equity fell that far "
                        "from its peak, new entries were blocked for the rest of "
                        "the run (exits still allowed). AlphaLive has no "
                        "equivalent control - its daily-loss limits reset every "
                        "trading day and its account equity is shared across "
                        "strategies - so the exported strategy would not behave "
                        "as backtested. Re-run with the drawdown halt disabled "
                        "to export."
                    ),
                }
            ),
            422,
        )

    try:
        config = load_config()
        export_json = _build_export_json(
            backtest_id=body.backtest_id,
            ticker=req["ticker"],
            strategy_name=req["strategy"],
            params=req["params"],
            start_date=req["start_date"],
            end_date=req["end_date"],
            initial_capital=req["initial_capital"],
            results=results,
            config=config,
            risk_settings=req.get("risk_settings"),
            interval=interval,
        )

        if StrategyExportSchema:
            try:
                validated = StrategyExportSchema.model_validate(export_json)
                export_json = validated.model_dump(mode="json", exclude_none=True)
            except ValidationError as e:
                logger.error("Export validation failed: %s", e)
                return (
                    jsonify(
                        {
                            "status": "error",
                            "message": f"Export validation failed: {str(e)}",
                        }
                    ),
                    422,
                )

        json_str = json.dumps(export_json, indent=2)
        filename = f"{req['strategy']}_{req['ticker']}_{datetime.now().strftime('%Y%m%d')}.json"

        response = Response(
            json_str,
            mimetype="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Backtest-Id": body.backtest_id,
            },
        )

        logger.info(
            "Exported strategy %s for %s (backtest %s)",
            req["strategy"],
            req["ticker"],
            body.backtest_id,
        )
        return response

    except Exception as e:
        logger.exception("Export failed for backtest %s", body.backtest_id)
        return jsonify({"status": "error", "message": str(e)}), 500

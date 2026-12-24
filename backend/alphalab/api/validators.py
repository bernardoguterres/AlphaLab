"""Pydantic request/response models for API validation."""

import math
import re
from datetime import datetime
from typing import Annotated, Literal, Optional

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

_BOOL_ADAPTER = TypeAdapter(bool)
_RSI_ADX_FILTER = "use_adx_filter"
_STRATEGY_BOOLEAN_PARAM = {
    "bollinger_breakout": "volume_filter",
    "rsi_mean_reversion": _RSI_ADX_FILTER,
}


def _coerce_boolean_param(field: str, value: object) -> bool:
    # Match the export schema's boolean coercion before simulation.
    try:
        return _BOOL_ADAPTER.validate_python(value)
    except ValidationError as exc:
        raise ValueError(f"{field} must be a valid boolean") from exc


def _normalize_strategy_boolean_param(
    params: dict | None, info: ValidationInfo
) -> dict | None:
    field = _STRATEGY_BOOLEAN_PARAM.get(info.data.get("strategy"))
    if field is None or params is None or field not in params:
        return params

    return {**params, field: _coerce_boolean_param(field, params[field])}


# Yahoo symbols: AAPL, BRK-B, ^GSPC, BTC-USD, ES=F, 7203.T
_TICKER_PATTERN = re.compile(r"\^?[A-Z0-9]{1,5}([.=-][A-Z0-9]{1,6})?")


def _clean_ticker(value: str) -> str:
    ticker = value.strip().upper()
    if not _TICKER_PATTERN.fullmatch(ticker):
        raise ValueError(f"Invalid ticker: {ticker[:20]}")
    return ticker


def _check_date(value: str) -> str:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValueError("Date must be in YYYY-MM-DD format") from None


def _check_capital(value: float) -> float:
    if not math.isfinite(value) or value < 1000:
        raise ValueError("Initial capital must be >= 1000")
    return value


Ticker = Annotated[str, AfterValidator(_clean_ticker)]
IsoDate = Annotated[str, AfterValidator(_check_date)]
Capital = Annotated[float, AfterValidator(_check_capital)]


class DateRange(BaseModel):
    start_date: IsoDate
    end_date: IsoDate

    @model_validator(mode="after")
    def validate_date_order(self):
        if self.start_date > self.end_date:
            raise ValueError("start_date must not be after end_date")
        return self


class FetchDataRequest(DateRange):
    tickers: list[str]
    interval: str = "1d"
    force_refresh: bool = False

    @field_validator("tickers")
    @classmethod
    def validate_tickers(cls, v):
        if len(v) == 0:
            raise ValueError("Must provide at least one ticker")
        if len(v) > 20:
            raise ValueError("Maximum 20 tickers per request")
        return [_clean_ticker(ticker) for ticker in v]

    @field_validator("interval")
    @classmethod
    def validate_interval(cls, v):
        if v not in ("1d", "1wk", "1mo"):
            raise ValueError("Interval must be one of: 1d, 1wk, 1mo")
        return v


class RiskSettings(BaseModel):
    """Risk management parameters for backtest.

    Not every field is simulated by AlphaLab's own backtest engine - all are
    validated here and, where relevant, exported unchanged to AlphaLive
    (see backend/alphalab/api/helpers.py's _build_export_json). Simulated
    by BacktestEngine/Portfolio: stop_loss_pct, take_profit_pct,
    max_position_size_pct (a cumulative cap), trailing_stop_enabled/
    trailing_stop_pct, and commission_per_trade (a flat USD fee charged on
    every filled order). Export-only, NOT simulated by AlphaLab (accepted,
    validated, and passed through export unchanged; no effect on AlphaLab's
    own returns/trades/metrics): max_daily_loss_pct (no "rest of day"
    concept in a bar-by-bar single-ticker backtest) and max_open_positions
    (the engine is single-ticker/single-position).
    """

    stop_loss_pct: float = 2.0
    take_profit_pct: float = 5.0
    max_position_size_pct: float = 10.0
    max_daily_loss_pct: float = 3.0
    max_open_positions: int = 5
    trailing_stop_enabled: bool = False
    trailing_stop_pct: float = 3.0
    commission_per_trade: float = 0.0

    @field_validator("stop_loss_pct")
    @classmethod
    def validate_stop_loss(cls, v):
        if not 0.1 <= v <= 50.0:
            raise ValueError("Stop loss must be between 0.1% and 50%")
        return v

    @field_validator("take_profit_pct")
    @classmethod
    def validate_take_profit(cls, v):
        if not 0.5 <= v <= 100.0:
            raise ValueError("Take profit must be between 0.5% and 100%")
        return v

    @field_validator("max_position_size_pct")
    @classmethod
    def validate_max_position(cls, v):
        if not 1.0 <= v <= 100.0:
            raise ValueError("Max position size must be between 1% and 100%")
        return v

    @field_validator("max_daily_loss_pct")
    @classmethod
    def validate_max_daily_loss(cls, v):
        if not 0.5 <= v <= 20.0:
            raise ValueError("Max daily loss must be between 0.5% and 20%")
        return v

    @field_validator("max_open_positions")
    @classmethod
    def validate_max_open(cls, v):
        if not 1 <= v <= 50:
            raise ValueError("Max open positions must be between 1 and 50")
        return v

    @field_validator("trailing_stop_pct")
    @classmethod
    def validate_trailing(cls, v):
        if v < 0.1 or v > 50.0:
            raise ValueError("Trailing stop must be between 0.1% and 50%")
        return v

    @field_validator("commission_per_trade")
    @classmethod
    def validate_commission(cls, v):
        if not 0.0 <= v <= 50.0:
            raise ValueError("Commission must be between $0 and $50")
        return v


class SimulationSettings(DateRange):
    """Settings shared by backtests and parameter research."""

    initial_capital: Capital = 100_000
    position_sizing: Literal["equal_weight", "volatility_weighted"] = "equal_weight"
    risk_settings: Optional[RiskSettings] = None
    interval: Optional[str] = None
    max_drawdown_pct: Optional[float] = None
    """Drawdown-halt threshold (percent, e.g. 40.0 = 40%), passed straight
    to BacktestEngine.run_backtest(). Previously accepted nowhere on this
    endpoint despite the docs describing it as required for weekly
    strategies (max_drawdown_pct=40 - the engine's 10% default halts them
    too early) - fixed 2026-08-15, Prompt 2.5 issue 3 (see
    FINAL_ENGINEERING_AUDIT.md / END_TO_END_VALIDATION.md). None (the
    default, matching an omitted field) leaves the engine's own 10% default
    unchanged.
    """
    drawdown_halt_enabled: bool = True
    """False runs the backtest with no drawdown halt. Only such a backtest
    can be exported: AlphaLive has no equivalent of this portfolio-level
    halt (it is evaluated on the simulated strategy's own equity curve and
    blocks entries for the rest of the run), so exporting a halted backtest
    would deploy behaviour that was never simulated.
    """

    @model_validator(mode="after")
    def validate_drawdown_halt(self):
        if not self.drawdown_halt_enabled and self.max_drawdown_pct is not None:
            raise ValueError(
                "max_drawdown_pct cannot be set when drawdown_halt_enabled is false"
            )
        return self

    @field_validator("max_drawdown_pct")
    @classmethod
    def validate_max_drawdown_pct(cls, v):
        if v is None:
            return v
        if not 1.0 <= v <= 100.0:
            raise ValueError("max_drawdown_pct must be between 1.0 and 100.0")
        return v

    @field_validator("interval")
    @classmethod
    def validate_interval(cls, v):
        if v is not None and v not in ("1d", "1wk", "1mo"):
            raise ValueError("Interval must be one of: 1d, 1wk, 1mo")
        return v

    def engine_options(self) -> dict:
        return self.model_dump(
            include={
                "position_sizing",
                "risk_settings",
                "max_drawdown_pct",
                "drawdown_halt_enabled",
            }
        )


MAX_MONTE_CARLO_RUNS = 10_000
MAX_OPTIMIZE_COMBINATIONS = 10_000


class BacktestRequest(SimulationSettings):
    ticker: Ticker
    strategy: str
    params: Optional[dict] = None
    monte_carlo_runs: int = Field(default=0, ge=0, le=MAX_MONTE_CARLO_RUNS)
    monte_carlo_seed: Optional[int] = None
    monte_carlo_block_length: Optional[int] = Field(default=None, ge=1, le=250)

    _normalize_params = field_validator("params")(_normalize_strategy_boolean_param)

    @field_validator("strategy")
    @classmethod
    def validate_strategy(cls, v):
        allowed = (
            "ma_crossover",
            "rsi_mean_reversion",
            "rsi_simple",
            "momentum_breakout",
            "bollinger_breakout",
            "vwap_reversion",
            "greenblatt_weekly",
            "bollinger_rsi_combo",
            "trend_adaptive_rsi",
        )
        if v not in allowed:
            raise ValueError(f"Strategy must be one of: {', '.join(allowed)}")
        return v

    @field_validator("position_sizing")
    @classmethod
    def validate_sizing(cls, v):
        if v not in ("equal_weight", "risk_parity", "volatility_weighted"):
            raise ValueError("Invalid position sizing method")
        return v


class OptimizeRequest(SimulationSettings):
    ticker: Ticker
    strategy: str
    param_grid: dict
    optimization_target: str = "sharpe_ratio"
    walk_forward: bool = False
    n_folds: int = 5

    @field_validator("param_grid")
    @classmethod
    def validate_grid_shape(cls, grid: dict) -> dict:
        if not grid:
            raise ValueError("param_grid must contain at least one parameter")
        combinations = 1
        for name, candidates in grid.items():
            if not isinstance(candidates, list) or not candidates:
                raise ValueError(f"{name} must be a non-empty list of values")
            combinations *= len(candidates)
        if combinations > MAX_OPTIMIZE_COMBINATIONS:
            raise ValueError(
                f"Parameter grid too large ({combinations} combinations, "
                f"max {MAX_OPTIMIZE_COMBINATIONS}). Use fewer values."
            )
        return grid

    @field_validator("param_grid")
    @classmethod
    def normalize_rsi_adx_grid(cls, grid: dict, info: ValidationInfo) -> dict:
        if (
            info.data.get("strategy") != "rsi_mean_reversion"
            or _RSI_ADX_FILTER not in grid
        ):
            return grid

        candidates = grid[_RSI_ADX_FILTER]
        if not isinstance(candidates, list):
            raise ValueError(f"{_RSI_ADX_FILTER} must be a list of booleans")
        return {
            **grid,
            _RSI_ADX_FILTER: [
                _coerce_boolean_param(_RSI_ADX_FILTER, value) for value in candidates
            ],
        }

    @field_validator("strategy")
    @classmethod
    def validate_strategy(cls, v):
        allowed = (
            "ma_crossover",
            "rsi_mean_reversion",
            "rsi_simple",
            "momentum_breakout",
            "bollinger_breakout",
            "vwap_reversion",
            "greenblatt_weekly",
            "bollinger_rsi_combo",
            "trend_adaptive_rsi",
        )
        if v not in allowed:
            raise ValueError(f"Strategy must be one of: {', '.join(allowed)}")
        return v

    @field_validator("optimization_target")
    @classmethod
    def validate_target(cls, v):
        allowed = ("sharpe_ratio", "total_return_pct", "max_drawdown_pct", "win_rate")
        if v not in allowed:
            raise ValueError(
                f"Optimization target must be one of: {', '.join(allowed)}"
            )
        return v

    @field_validator("n_folds")
    @classmethod
    def validate_folds(cls, v):
        if not 2 <= v <= 10:
            raise ValueError("n_folds must be between 2 and 10")
        return v


class HeatmapRequest(SimulationSettings):
    """Request for parameter heatmap visualization."""

    ticker: Ticker
    strategy: str
    param1_name: str
    param1_min: float
    param1_max: float
    param1_step: float
    param2_name: str
    param2_min: float
    param2_max: float
    param2_step: float
    fixed_params: Optional[dict] = None

    @field_validator("fixed_params")
    @classmethod
    def normalize_rsi_adx_fixed_params(
        cls, params: dict | None, info: ValidationInfo
    ) -> dict | None:
        if info.data.get("strategy") != "rsi_mean_reversion":
            return params

        # Each cell's axis values override the corresponding fixed parameters.
        if _RSI_ADX_FILTER in (
            info.data.get("param1_name"),
            info.data.get("param2_name"),
        ):
            return params
        return _normalize_strategy_boolean_param(params, info)

    @field_validator("strategy")
    @classmethod
    def validate_strategy(cls, v):
        allowed = (
            "ma_crossover",
            "rsi_mean_reversion",
            "rsi_simple",
            "momentum_breakout",
            "bollinger_breakout",
            "vwap_reversion",
            "greenblatt_weekly",
            "bollinger_rsi_combo",
            "trend_adaptive_rsi",
        )
        if v not in allowed:
            raise ValueError(f"Strategy must be one of: {', '.join(allowed)}")
        return v


class CompareRequest(SimulationSettings):
    ticker: Ticker
    strategies: list[str]

    @field_validator("strategies")
    @classmethod
    def validate_strategies(cls, v):
        v = list(dict.fromkeys(v))
        if len(v) < 2:
            raise ValueError("Need at least 2 strategies to compare")
        return v


class ExportStrategyRequest(BaseModel):
    """Request to export a strategy config for AlphaLive."""

    backtest_id: str


class BatchBacktestRequest(SimulationSettings):
    """Request to run batch backtests across multiple tickers."""

    tickers: list[str]
    strategy: str
    params: Optional[dict] = None

    _normalize_params = field_validator("params")(_normalize_strategy_boolean_param)

    @field_validator("tickers")
    @classmethod
    def validate_tickers(cls, v):
        if len(v) == 0:
            raise ValueError("Must provide at least one ticker")
        if len(v) > 20:
            raise ValueError("Maximum 20 tickers per batch request")
        # Clean and validate tickers
        cleaned = []
        for t in v:
            t = t.upper().strip()
            if not t:
                continue
            cleaned.append(t)
        if len(cleaned) == 0:
            raise ValueError("Must provide at least one valid ticker")
        return list(dict.fromkeys(cleaned))

    @field_validator("strategy")
    @classmethod
    def validate_strategy(cls, v):
        allowed = (
            "ma_crossover",
            "rsi_mean_reversion",
            "rsi_simple",
            "momentum_breakout",
            "bollinger_breakout",
            "vwap_reversion",
            "greenblatt_weekly",
            "bollinger_rsi_combo",
            "trend_adaptive_rsi",
        )
        if v not in allowed:
            raise ValueError(f"Strategy must be one of: {', '.join(allowed)}")
        return v

    @field_validator("position_sizing")
    @classmethod
    def validate_sizing(cls, v):
        if v not in ("equal_weight", "risk_parity", "volatility_weighted"):
            raise ValueError("Invalid position sizing method")
        return v


class PortfolioStrategy(BaseModel):
    """Single strategy in portfolio optimization."""

    backtest_id: str
    ticker: str
    strategy: str


class PortfolioConstraints(BaseModel):
    """Portfolio optimization constraints."""

    max_weight_per_strategy: float = 0.4
    min_weight_per_strategy: float = 0.05
    target_return: Optional[float] = None

    @field_validator("max_weight_per_strategy")
    @classmethod
    def validate_max_weight(cls, v):
        if not 0.0 < v <= 1.0:
            raise ValueError("max_weight_per_strategy must be between 0 and 1")
        return v

    @field_validator("min_weight_per_strategy")
    @classmethod
    def validate_min_weight(cls, v):
        if not 0.0 <= v < 1.0:
            raise ValueError("min_weight_per_strategy must be between 0 and 1")
        return v


class PortfolioOptimizeRequest(BaseModel):
    """Request to optimize portfolio weights."""

    strategies: list[PortfolioStrategy]
    method: str = "max_sharpe"
    constraints: Optional[PortfolioConstraints] = None

    @field_validator("strategies")
    @classmethod
    def validate_strategies(cls, v):
        if len(v) < 1:
            raise ValueError("Must provide at least 1 strategy")
        if len(v) > 20:
            raise ValueError("Maximum 20 strategies per portfolio")
        return v

    @field_validator("method")
    @classmethod
    def validate_method(cls, v):
        allowed = ("max_sharpe", "min_variance", "equal_weight", "risk_parity")
        if v not in allowed:
            raise ValueError(f"Method must be one of: {', '.join(allowed)}")
        return v

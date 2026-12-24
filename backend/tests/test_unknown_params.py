"""Regression tests for strategy parameter validation: every strategy must
reject an unrecognized parameter name at construction time rather than
silently accepting it into self.params and never reading it (a typo like
"lookbakc" or a stale/foreign param name used to pass through validate_params
untouched, with no signal that it had zero effect on generate_signals()).

Also verifies the specific naming facts the docs state and this
hardening pass was asked to confirm: rsi_simple uses `period` (default 14),
not `rsi_period`; greenblatt_weekly uses `trailing_stop_pct` internally as a
0-1 fraction.
"""

import pytest

from alphalab.strategies.implementations import (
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

# (strategy_class, one valid non-default param to prove the class still
# constructs fine, unknown param name to prove rejection)
STRATEGIES = [
    (MovingAverageCrossover, {"short_window": 10}),
    (RSIMeanReversion, {"rsi_period": 10}),
    (RSISimple, {"period": 10}),
    (MomentumBreakout, {"lookback": 10}),
    (BollingerBreakout, {"bb_period": 10}),
    (VWAPReversion, {"vwap_period": 10}),
    (BollingerRSICombo, {"bb_period": 10}),
    (TrendAdaptiveRSI, {"trend_sma": 40}),
    (GreenblattWeekly, {"fast_sma": 5, "slow_sma": 20}),
]


class TestUnknownParameterRejection:

    @pytest.mark.parametrize("strategy_cls,valid_override", STRATEGIES)
    def test_unknown_param_is_rejected(self, strategy_cls, valid_override):
        bad = dict(valid_override)
        bad["definitely_not_a_real_param"] = 123
        with pytest.raises(ValueError, match="unknown parameter"):
            strategy_cls(bad)


class TestParameterIsolation:
    """A parameter belonging to one strategy must not be silently accepted
    by an unrelated strategy just because the name happens to exist
    somewhere in the codebase (e.g. `bb_period` is BollingerBreakout's and
    BollingerRSICombo's, not MovingAverageCrossover's)."""

    def test_trailing_stop_pct_rejected_by_momentum_breakout(self):
        """momentum_breakout has its own `trailing_stop_atr_mult` -
        greenblatt_weekly's differently-shaped `trailing_stop_pct` (a 0-1
        fraction, not an ATR multiplier) must not silently apply."""
        with pytest.raises(ValueError, match="unknown parameter"):
            MomentumBreakout({"trailing_stop_pct": 0.20})


ALL_STRATEGIES = [strategy_class for strategy_class, _ in STRATEGIES]


def _parameters(*kinds):
    return [
        pytest.param(strategy_class, name, id=f"{strategy_class.__name__}-{name}")
        for strategy_class in ALL_STRATEGIES
        for name, default in strategy_class().params.items()
        if type(default) in kinds
    ]


@pytest.mark.parametrize("strategy_class,name", _parameters(int, float))
def test_number_parameter_rejects_other_values(strategy_class, name):
    """Such a value used to crash inside the indicator code (HTTP 500) or be
    ignored, giving a normal-looking result for other settings."""
    for value in ("10", None, [1], {}, True, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match=name):
            strategy_class({name: value})


@pytest.mark.parametrize("strategy_class,name", _parameters(bool))
def test_flag_parameter_rejects_other_values(strategy_class, name):
    for value in ("false", 2, None):
        with pytest.raises(ValueError, match=name):
            strategy_class({name: value})
    # A heatmap axis sends 0 and 1.
    assert strategy_class({name: 0}).params[name] is False
    assert strategy_class({name: 1.0}).params[name] is True


@pytest.mark.parametrize(
    "strategy_class,name,value",
    [
        (MovingAverageCrossover, "short_window", 10.5),
        (MovingAverageCrossover, "long_window", 1e308),
        (MovingAverageCrossover, "volume_avg_period", 0),
        (TrendAdaptiveRSI, "trend_lookback", 0),
        (GreenblattWeekly, "min_hold_bars", 0.5),
    ],
)
def test_bar_count_must_be_a_usable_whole_number(strategy_class, name, value):
    with pytest.raises(ValueError, match=name):
        strategy_class({name: value})


def test_whole_number_given_as_float_is_accepted():
    params = MovingAverageCrossover({"short_window": 10.0, "cooldown_days": 0}).params
    assert params["short_window"] == 10 and isinstance(params["short_window"], int)


def _signals(strategy, data):
    return strategy.generate_signals(data)["signal"].tolist()


def test_rsi_simple_uses_its_period(featured_data):
    """It always read the ready-made 14-bar RSI, whatever the period was."""
    default = _signals(RSISimple(), featured_data)
    assert _signals(RSISimple({"period": 5}), featured_data) != default
    # The default is unchanged: same signals as from the 14-bar column.
    rsi = featured_data["RSI"]
    assert default == ((rsi < 40).astype(int) - (rsi > 60).astype(int)).tolist()


def test_trend_adaptive_rsi_accepts_any_trend_window(featured_data):
    """Only 10, 20, 50, 100 and 200 worked; any other window failed the whole
    backtest although AlphaLive accepts 10 to 200."""
    strategy = TrendAdaptiveRSI({"trend_sma": 35})
    assert strategy.backtest_ready_check(featured_data)
    signals = _signals(strategy, featured_data)
    assert any(signals)
    precomputed = _signals(TrendAdaptiveRSI({"trend_sma": 50}), featured_data)
    without_column = featured_data.drop(columns="SMA_50")
    assert _signals(TrendAdaptiveRSI({"trend_sma": 50}), without_column) == precomputed

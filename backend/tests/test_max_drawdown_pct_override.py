"""Tests for the max_drawdown_pct override on POST /api/strategies/backtest
(Prompt 2.5 remediation, 2026-08-15 - see FINAL_ENGINEERING_AUDIT.md /
END_TO_END_VALIDATION.md issue 3).

Before this fix, BacktestRequest had no max_drawdown_pct field at all - the
single-backtest endpoint could not receive an override, silently diverging
from the documented requirement to pass max_drawdown_pct=40 for
weekly strategies (the engine's 10% default halts them too early).
"""

import pytest

from alphalab.api.validators import BacktestRequest


@pytest.mark.parametrize("value", [0.0, -5.0, 150.0])
def test_max_drawdown_pct_rejects_nonsensical_values(value):
    with pytest.raises(ValueError):
        BacktestRequest(
            ticker="AAPL",
            strategy="ma_crossover",
            start_date="2020-01-01",
            end_date="2020-06-01",
            max_drawdown_pct=value,
        )

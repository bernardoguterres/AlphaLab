"""Canonical Wilder RSI tests (Prompt 2.5 remediation, 2026-08-15).

See FINAL_ENGINEERING_AUDIT.md / END_TO_END_VALIDATION.md for the two
defects this fixes: (A) rsi_period was accepted by RSIMeanReversion but
never actually used - the strategy always read a fixed, hardcoded
RSI(14) column; (B) AlphaLab's old RSI formula (raw EWM, no warm-up
guard) and AlphaLive's (the `ta` library) disagreed numerically.

The golden values below are pinned literals, independently duplicated in
AlphaLive's tests/test_rsi_wilder.py - both repos assert against the SAME
numbers rather than importing a shared dependency, matching this
project's "two independent implementations + parity test" pattern.
"""

import pandas as pd
import pytest

from alphalab.strategies.implementations.rsi_mean_reversion import (
    RSIMeanReversion,
    rsi_wilder,
)

# 30-bar deterministic mixed sequence (small up/down zigzag riding a
# gentle uptrend) - exercises both gains and losses every period.
GOLDEN_CLOSES = [
    100.00,
    100.50,
    100.25,
    101.00,
    100.75,
    101.50,
    102.00,
    101.25,
    102.50,
    103.00,
    102.75,
    103.50,
    104.00,
    103.25,
    104.50,
    105.00,
    104.25,
    105.50,
    106.00,
    105.25,
    106.50,
    107.00,
    106.25,
    107.50,
    108.00,
    107.25,
    108.50,
    109.00,
    108.25,
    109.50,
]


def _close():
    return pd.Series(GOLDEN_CLOSES)


def test_rsi_wilder_steady_state_values_period_21():
    r = rsi_wilder(_close(), 21)
    assert r.iloc[29] == pytest.approx(72.112145, abs=1e-5)


def test_rsi_wilder_flat_price_is_50():
    """No movement at all: avg_gain == avg_loss == 0 -> RSI = 50, not NaN
    or a division-by-zero artifact."""
    r = rsi_wilder(pd.Series([100.0] * 40), 14)
    assert r.iloc[14:].eq(50.0).all()


def test_rsi_wilder_too_short_series_is_all_nan():
    r = rsi_wilder(pd.Series([100.0, 101.0, 99.0]), 14)
    assert r.isna().all()


# ---------------------------------------------------------------------------
# Parameter functionality: rsi_period must genuinely change values, and can
# change which bars trigger a signal.
# ---------------------------------------------------------------------------

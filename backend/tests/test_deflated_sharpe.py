"""Tests for the Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014)."""

import pytest

from alphalab.backtest.deflated_sharpe import (
    deflated_sharpe_ratio,
    DeflatedSharpeResult,
)


class TestDeflatedSharpeRatio:
    def test_returns_dataclass_with_expected_fields(self):
        result = deflated_sharpe_ratio(
            sharpe_annualized=1.0,
            skewness=0.0,
            kurtosis_pearson=3.0,
            n_observations=200,
            n_trials=6,
            periods_per_year=52,
        )
        assert isinstance(result, DeflatedSharpeResult)
        assert 0.0 <= result.deflated_sharpe_ratio <= 1.0

    def test_single_trial_has_zero_null_penalty(self):
        result = deflated_sharpe_ratio(
            sharpe_annualized=1.0,
            skewness=0.0,
            kurtosis_pearson=3.0,
            n_observations=200,
            n_trials=1,
            periods_per_year=52,
        )
        assert result.expected_max_sharpe_under_null_period == 0.0

    def test_significant_flag_matches_threshold(self):
        # A very high Sharpe with ample observations should clear 0.95.
        result = deflated_sharpe_ratio(
            sharpe_annualized=3.0,
            skewness=0.0,
            kurtosis_pearson=3.0,
            n_observations=500,
            n_trials=6,
            periods_per_year=52,
        )
        assert result.significant_at_95pct == (result.deflated_sharpe_ratio > 0.95)
        assert result.significant_at_95pct is True

    def test_too_few_observations_raises(self):
        with pytest.raises(ValueError):
            deflated_sharpe_ratio(
                sharpe_annualized=1.0,
                skewness=0.0,
                kurtosis_pearson=3.0,
                n_observations=1,
                n_trials=6,
                periods_per_year=52,
            )

    def test_zero_trials_raises(self):
        with pytest.raises(ValueError):
            deflated_sharpe_ratio(
                sharpe_annualized=1.0,
                skewness=0.0,
                kurtosis_pearson=3.0,
                n_observations=200,
                n_trials=0,
                periods_per_year=52,
            )

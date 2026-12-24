"""Tests for RelativeStrengthRanker (Levy 1967 price/SMA relative strength)."""

import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.screener.relative_strength_ranker import RelativeStrengthRanker


def _series(closes: list[float], start="2023-01-06") -> pd.DataFrame:
    dates = pd.bdate_range(start, periods=len(closes), freq="W-FRI")
    return pd.DataFrame({"Close": closes}, index=dates)


class TestRelativeStrengthRanker:

    def test_excludes_tickers_with_insufficient_history(self):
        price_data = {
            "A": _series([100.0] * 26),
            "SHORT": _series([100.0] * 10),  # < 26 weeks
        }
        ranker = RelativeStrengthRanker(sma_weeks=26)
        results = ranker.rank(price_data)

        tickers = {r.ticker for r in results}
        assert "SHORT" not in tickers
        assert "A" in tickers

    def test_excludes_empty_or_missing_dataframes(self):
        price_data = {
            "A": _series([100.0] * 26),
            "EMPTY": pd.DataFrame({"Close": []}),
            "NONE": None,
        }
        ranker = RelativeStrengthRanker(sma_weeks=26)
        results = ranker.rank(price_data)

        tickers = {r.ticker for r in results}
        assert tickers == {"A"}

    def test_relative_strength_is_price_over_sma(self):
        closes = [100.0] * 25 + [130.0]
        price_data = {"A": _series(closes)}
        ranker = RelativeStrengthRanker(sma_weeks=26)
        results = ranker.rank(price_data)

        expected_sma = sum(closes) / 26
        assert results[0].sma == pytest.approx(expected_sma)
        assert results[0].price == pytest.approx(130.0)
        assert results[0].relative_strength == pytest.approx(130.0 / expected_sma)

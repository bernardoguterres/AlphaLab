"""Tests for PortfolioConstructor (cross-sectional rank -> top-N -> sized basket)."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pytest

import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alphalab.backtest.portfolio_constructor import PortfolioConstructor


@dataclass
class _FakeCandidate:
    ticker: str
    combined_rank: int


def _make_price_data(tickers, n=120, seed=42, start="2021-01-01", drift=None):
    """Synthetic weekly Close-price series per ticker, common DatetimeIndex."""
    rng = np.random.RandomState(seed)
    dates = pd.bdate_range(start, periods=n, freq="W-FRI")
    data = {}
    for i, t in enumerate(tickers):
        mu = (drift or {}).get(t, 0.001)
        rets = rng.normal(mu, 0.02, n)
        close = 100 * np.cumprod(1 + rets)
        data[t] = pd.DataFrame({"Close": close}, index=dates)
    return data


class TestPortfolioConstructor:
    """Tests for PortfolioConstructor class."""

    def test_raises_with_fewer_than_two_tickers_available(self):
        candidates = [_FakeCandidate("A", combined_rank=1)]
        price_data = _make_price_data(["A"])
        pc = PortfolioConstructor(top_n=5, rebalance_period_bars=52)

        with pytest.raises(ValueError):
            pc.run(candidates, price_data)

    def test_missing_price_data_ticker_is_skipped_not_fatal(self):
        candidates = [
            _FakeCandidate("A", combined_rank=1),
            _FakeCandidate("B", combined_rank=2),
            _FakeCandidate("NODATA", combined_rank=3),
        ]
        price_data = _make_price_data(["A", "B"])  # NODATA missing entirely
        pc = PortfolioConstructor(top_n=3, rebalance_period_bars=52)
        result = pc.run(candidates, price_data)

        assert "NODATA" not in result.tickers_used
        assert set(result.tickers_used) == {"A", "B"}

    def test_only_equal_weight_supported(self):
        with pytest.raises(NotImplementedError):
            PortfolioConstructor(weighting="rank_weighted")

    def test_missing_both_candidates_and_rank_fn_raises(self):
        pc = PortfolioConstructor(top_n=2, rebalance_period_bars=52)
        with pytest.raises(ValueError, match="Must provide either"):
            pc.run(price_data=_make_price_data(["A", "B"]))


class TestPortfolioConstructorDynamicRanking:
    """rank_fn mode (added 2026-07-12) - re-ranks the FULL universe at every
    rebalance using only trailing data, for genuinely time-varying signals
    like relative-strength rotation (unlike Greenblatt's static candidates,
    which are correct only because the fundamentals data has no
    point-in-time source to re-rank against)."""

    def test_calls_rank_fn_with_trailing_data_only_no_lookahead(self):
        price_data = _make_price_data(["A", "B", "C", "D"], n=104)
        seen_max_dates = []

        def rank_fn(trailing):
            seen_max_dates.append(max(df.index.max() for df in trailing.values()))
            return [
                _FakeCandidate(t, i + 1) for i, t in enumerate(["A", "B", "C", "D"])
            ]

        pc = PortfolioConstructor(top_n=2, rebalance_period_bars=52)
        result = pc.run(price_data=price_data, rank_fn=rank_fn)

        rebalance_dates = sorted(set(r.date for r in result.rebalance_history))
        assert len(rebalance_dates) == 2
        assert seen_max_dates[0] == rebalance_dates[0]
        assert seen_max_dates[1] == rebalance_dates[1]

    def test_dropped_ticker_is_force_sold_to_zero(self):
        price_data = _make_price_data(["A", "B", "C", "D"], n=104)
        call_count = {"n": 0}

        def rank_fn(trailing):
            call_count["n"] += 1
            order = (
                ["A", "B", "C", "D"] if call_count["n"] == 1 else ["C", "D", "A", "B"]
            )
            return [_FakeCandidate(t, i + 1) for i, t in enumerate(order)]

        pc = PortfolioConstructor(top_n=2, rebalance_period_bars=52)
        result = pc.run(price_data=price_data, rank_fn=rank_fn)

        assert result.final_portfolio.get_position("A") == 0
        assert result.final_portfolio.get_position("C") > 0

    def test_universe_smaller_than_two_raises(self):
        pc = PortfolioConstructor(top_n=2, rebalance_period_bars=52)
        with pytest.raises(ValueError):
            pc.run(
                price_data=_make_price_data(["A"]),
                rank_fn=lambda td: [_FakeCandidate("A", 1)],
            )

"""Every reported metric, worked out a second time from its definition.

Plain Python on purpose: no pandas and nothing from the module under test, so
that both can only agree when both are right."""

import math
import random
import statistics as st
from datetime import date, timedelta

import pytest

from alphalab.backtest.metrics import PerformanceMetrics

RF = 0.04


def _dates(step, count):
    day, out = date(2022, 11, 1), []
    while len(out) < count:
        if step == 7 or day.weekday() < 5:
            out.append(day)
        day += timedelta(days=step)
    return out


def _curves(seed, step, count):
    """A strategy that is out of the market now and then, and a benchmark."""
    rng = random.Random(seed)
    strategy, benchmark = [10_000.0], [10_000.0]
    for i in range(1, count):
        market = rng.gauss(0.0004, 0.012)
        own = 0.0 if i % 9 == 0 else 0.7 * market + rng.gauss(0.0002, 0.006)
        strategy.append(strategy[-1] * (1 + own))
        benchmark.append(benchmark[-1] * (1 + market))
    return _dates(step, count), strategy, benchmark


def _points(days, values):
    return [{"date": d.isoformat(), "value": v} for d, v in zip(days, values)]


def _returns(values):
    return [b / a - 1 for a, b in zip(values, values[1:])]


def _quantile(values, q):
    ordered = sorted(values)
    place = (len(ordered) - 1) * q
    low = int(place)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (place - low)


def _by_period(days, values, key):
    last = {}
    for d, v in zip(days, values):
        last[key(d)] = v
    starts = [values[0], *list(last.values())[:-1]]
    return [end / start - 1 for start, end in zip(starts, last.values())]


def _streak(returns, sign):
    best = run = 0
    for r in returns:
        run = run + 1 if r * sign > 0 else 0
        best = max(best, run)
    return best


CASES = [(1, 1, 700, 252), (2, 1, 700, 252), (3, 7, 180, 52), (4, 1, 60, 252)]


@pytest.fixture(params=CASES, ids=lambda c: f"seed{c[0]}-step{c[1]}-{c[2]}bars")
def case(request):
    seed, step, count, periods = request.param
    days, strategy, benchmark = _curves(seed, step, count)
    trade = [{"ticker": "X", "status": "rejected", "side": "buy", "shares": 1}]
    reported = PerformanceMetrics(risk_free_rate=RF).calculate_all(
        _points(days, strategy), trade, _points(days, benchmark)
    )
    return days, strategy, benchmark, periods, reported


def test_returns(case):
    days, values, _, periods, reported = case
    r, got = _returns(values), reported["returns"]
    years = (days[-1] - days[0]).days / 365.25
    mean, n = st.fmean(r), len(r)
    m2, m3, m4 = (st.fmean([(x - mean) ** k for x in r]) for k in (2, 3, 4))
    skew = m3 / m2**1.5 * math.sqrt(n * (n - 1)) / (n - 2)
    excess = m4 / m2**2 - 3
    kurtosis = (n - 1) / ((n - 2) * (n - 3)) * ((n + 1) * excess + 6)

    assert reported["assumptions"]["periods_per_year"] == periods
    assert reported["assumptions"]["risk_free_rate_pct"] == 4.0
    total = values[-1] / values[0]
    assert got["total_return_pct"] == pytest.approx((total - 1) * 100, abs=0.006)
    cagr = (total ** (1 / years) - 1) * 100
    assert got["cagr_pct"] == pytest.approx(cagr, abs=0.006)
    assert got["mean_daily_return"] == pytest.approx(mean * 100, abs=6e-5)
    assert got["std_daily_return"] == pytest.approx(st.stdev(r) * 100, abs=6e-5)
    assert got["skewness"] == pytest.approx(skew, abs=6e-5)
    assert got["kurtosis"] == pytest.approx(kurtosis, abs=6e-5)
    assert got["best_day_pct"] == pytest.approx(max(r) * 100, abs=0.006)
    assert got["worst_day_pct"] == pytest.approx(min(r) * 100, abs=0.006)
    monthly = _by_period(days, values, lambda d: (d.year, d.month))
    yearly = _by_period(days, values, lambda d: d.year)
    assert got["monthly_returns"] == pytest.approx(
        [100 * m for m in monthly], abs=0.006
    )
    assert got["yearly_returns"] == pytest.approx([100 * y for y in yearly], abs=0.006)


def test_risk(case):
    days, values, _, periods, reported = case
    r, got = _returns(values), reported["risk"]
    vol = st.stdev(r) * math.sqrt(periods)
    yearly = st.fmean(r) * periods
    below = math.sqrt(st.fmean([min(x - RF / periods, 0) ** 2 for x in r]))
    tail = [x for x in r if x <= _quantile(r, 0.05)]
    calmar = reported["returns"]["cagr_pct"] / -reported["drawdown"]["max_drawdown_pct"]

    assert got["volatility_annual_pct"] == pytest.approx(vol * 100, abs=0.006)
    assert got["sharpe_ratio"] == pytest.approx((yearly - RF) / vol, abs=6e-5)
    assert got["sharpe_ratio_zero_rf"] == pytest.approx(yearly / vol, abs=6e-5)
    sortino = (yearly - RF) / (below * math.sqrt(periods))
    assert got["sortino_ratio"] == pytest.approx(sortino, abs=6e-5)
    assert got["calmar_ratio"] == pytest.approx(calmar, abs=6e-5)
    assert got["var_95_pct"] == pytest.approx(_quantile(r, 0.05) * 100, abs=6e-5)
    assert got["var_99_pct"] == pytest.approx(_quantile(r, 0.01) * 100, abs=6e-5)
    assert got["cvar_95_pct"] == pytest.approx(st.fmean(tail) * 100, abs=6e-5)


def test_drawdown(case):
    days, values, _, _, reported = case
    got = reported["drawdown"]
    falls, peak, peak_day, spells, start = [], values[0], days[0], [], None
    for d, v in zip(days, values):
        if v >= peak:
            if start is not None:
                spells.append((d - start).days)
            peak, start = v, None
        elif start is None:
            start = previous
        falls.append((v / peak - 1) * 100)
        previous = d
    if start is not None:
        spells.append((days[-1] - start).days)
    worst = falls.index(min(falls))
    top = max(values[: worst + 1])
    back = [d for d, v in zip(days[worst:], values[worst:]) if v >= top]

    assert got["drawdown_series"] == pytest.approx(falls, abs=0.006)
    assert got["max_drawdown_pct"] == pytest.approx(min(falls), abs=0.006)
    under = [f for f in falls if f < 0]
    assert got["avg_drawdown_pct"] == pytest.approx(st.fmean(under), abs=0.006)
    assert got["max_drawdown_duration_days"] == max(spells)
    assert got["avg_drawdown_duration_days"] == pytest.approx(
        st.fmean(spells), abs=0.051
    )
    assert got["recovery_days"] == ((back[0] - days[worst]).days if back else None)


def test_consistency(case):
    days, values, _, periods, reported = case
    r, got = _returns(values), reported["consistency"]
    months = _by_period(days, values, lambda d: (d.year, d.month))
    years = _by_period(days, values, lambda d: d.year)
    good = sum(m > 0 for m in months)
    falls = [(v / max(values[: i + 1]) - 1) * 100 for i, v in enumerate(values)]

    assert (got["profitable_months"], got["total_months"]) == (good, len(months))
    share = good / len(months) * 100
    assert got["profitable_months_pct"] == pytest.approx(share, abs=0.051)
    assert got["profitable_years"] == sum(y > 0 for y in years)
    assert got["total_years"] == len(years)
    assert got["longest_win_streak"] == _streak(r, 1)
    assert got["longest_loss_streak"] == _streak(r, -1)
    ulcer = math.sqrt(st.fmean([f * f for f in falls]))
    assert got["ulcer_index"] == pytest.approx(ulcer, abs=6e-5)
    latest = r[-periods:]
    rolling = st.fmean(latest) / st.stdev(latest) * math.sqrt(periods)
    expected = rolling if len(r) >= periods else 0
    assert got["rolling_sharpe_latest"] == pytest.approx(expected, abs=6e-5)


def test_comparison_with_the_benchmark(case):
    _, values, benchmark, periods, reported = case
    own, market, got = _returns(values), _returns(benchmark), reported["vs_benchmark"]
    beta = st.covariance(own, market) / st.variance(market)
    alpha = (st.fmean(own) - beta * st.fmean(market)) * periods
    active = [a - b for a, b in zip(own, market)]
    error = st.stdev(active) * math.sqrt(periods)
    t = st.fmean(active) / (st.stdev(active) / math.sqrt(len(active)))

    assert got["beta"] == pytest.approx(beta, abs=6e-5)
    assert got["alpha_annual_pct"] == pytest.approx(alpha * 100, abs=0.006)
    assert got["tracking_error_pct"] == pytest.approx(error * 100, abs=0.006)
    ratio = st.fmean(active) * periods / error
    assert got["information_ratio"] == pytest.approx(ratio, abs=6e-5)
    for name, side in (("up", 1), ("down", -1)):
        chosen = [(a, b) for a, b in zip(own, market) if b * side > 0]
        capture = st.fmean([a for a, _ in chosen]) / st.fmean([b for _, b in chosen])
        assert got[f"{name}_capture_pct"] == pytest.approx(capture * 100, abs=0.006)
    assert got["active_return_t_stat"] == pytest.approx(t, abs=6e-5)
    # Two-sided; the normal distribution is close enough for these lengths.
    p = 2 * (1 - st.NormalDist().cdf(abs(t)))
    assert got["active_return_p_value"] == pytest.approx(p, abs=0.01)


def _order(day, side, shares, price, cash, fee=1.0, status="filled", ticker="X"):
    return {
        "ticker": ticker,
        "side": side,
        "shares": shares,
        "filled_price": price,
        "commission": fee,
        "status": status,
        "timestamp": f"2024-01-{day:02d} 00:00:00",
        "portfolio_cash": cash,
    }


def test_trades_and_exposure_worked_out_by_hand():
    """X: 10 at 100 and 10 at 110, sold 15 at 120 and 5 at 90, 4 dollars of fees:
    10 x 20 + 5 x 10 - 5 x 20 - 4 = 146. Y: 10 at 50, sold at 47: -32.
    Z: 1 at 10, still held and worth 15."""
    orders = [
        _order(3, "buy", 10, 100, 8_999),
        _order(4, "buy", 10, 110, 7_898),
        _order(4, "buy", 99, 110, 7_898, status="rejected"),
        _order(5, "sell", 15, 120, 9_697),
        _order(8, "sell", 5, 90, 10_146),
        _order(9, "buy", 10, 50, 9_645, ticker="Y"),
        _order(10, "sell", 10, 47, 10_114, ticker="Y"),
        _order(11, "buy", 1, 10, 10_103, ticker="Z"),
    ]
    values = [10_000, 9_999, 10_098, 10_297, 10_146, 10_145, 10_114, 10_118]
    days = [date(2024, 1, d) for d in (2, 3, 4, 5, 8, 9, 10, 11)]
    reported = PerformanceMetrics(RF).calculate_all(_points(days, values), orders)
    got = reported["trades"]
    assert (got["round_trips"], got["total_trades"]) == (2, 2)
    assert (got["filled_orders"], got["rejected_orders"]) == (7, 1)
    assert got["win_rate"] == 0.5
    assert (got["avg_win"], got["avg_loss"]) == (146.0, -32.0)
    assert (got["best_trade"], got["worst_trade"]) == (146.0, -32.0)
    assert got["profit_factor"] == 4.5625
    assert got["expectancy"] == 57.0
    assert got["total_commission"] == 7.0
    assert got["open_trades"] == 1
    assert got["open_trades_pnl"] == 4.0  # 118 in all, less 146 and -32
    held = [0, 1_000, 2_200, 600, 0, 500, 0, 15]
    share = st.fmean([h / v for h, v in zip(held, values)]) * 100
    exposure = reported["assumptions"]["average_exposure_pct"]
    assert exposure == pytest.approx(share, abs=0.006)


def test_loss_only_and_win_only_expectancy():
    def expectancy(price):
        orders = [_order(3, "buy", 1, 100, 0, 0), _order(4, "sell", 1, price, 0, 0)]
        return PerformanceMetrics._trade_metrics(orders)

    assert expectancy(130)["expectancy"] == 30.0
    assert expectancy(130)["win_rate"] == 1.0
    assert expectancy(80)["expectancy"] == -20.0
    assert expectancy(80)["profit_factor"] == 0

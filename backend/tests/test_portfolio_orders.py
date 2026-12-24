"""Orders, sizing and exit levels of the backtest's Portfolio, checked by hand."""

import pytest

from alphalab.backtest.order import Order, OrderSide, OrderStatus
from alphalab.backtest.portfolio import Portfolio


def _portfolio(**settings):
    defaults = dict(
        initial_capital=10_000.0,
        slippage_pct=0.0,
        max_position_pct=100.0,
        cash_reserve_pct=0.0,
        max_drawdown_pct=None,
    )
    return Portfolio(**(defaults | settings))


def _buy(portfolio, shares, price):
    return portfolio.execute_order(
        Order(ticker="X", side=OrderSide.BUY, shares=shares), {"X": price}
    )


def _sell(portfolio, shares, price):
    return portfolio.execute_order(
        Order(ticker="X", side=OrderSide.SELL, shares=shares), {"X": price}
    )


@pytest.mark.parametrize("price", [0.0, -1.0, None])
@pytest.mark.parametrize("side", [OrderSide.BUY, OrderSide.SELL])
def test_order_without_a_usable_price_is_rejected(side, price):
    portfolio = _portfolio()
    _buy(portfolio, 10, 100.0)
    order = portfolio.execute_order(
        Order(ticker="X", side=side, shares=5), {"X": price}
    )
    assert order.status == OrderStatus.REJECTED
    assert portfolio.positions == {"X": 10}
    assert portfolio.cash == 9_000.0


def test_position_cap_counts_the_shares_already_held():
    """20% of 10,000 is 2,000: 15 held at 100 leave room for 5 more."""
    portfolio = _portfolio(max_position_pct=20.0)
    assert _buy(portfolio, 15, 100.0).status == OrderStatus.FILLED
    refused = _buy(portfolio, 6, 100.0)
    assert refused.status == OrderStatus.REJECTED
    assert refused.reason == "Position exceeds 20% limit"
    assert _buy(portfolio, 5, 100.0).status == OrderStatus.FILLED
    assert portfolio.positions == {"X": 20}


def test_average_cost_after_an_add_on_a_partial_sale_and_a_new_entry():
    portfolio = _portfolio()
    _buy(portfolio, 10, 100.0)
    _buy(portfolio, 30, 120.0)
    assert portfolio.avg_cost["X"] == pytest.approx(115.0)
    _sell(portfolio, 15, 130.0)
    assert portfolio.avg_cost["X"] == pytest.approx(115.0)
    assert _sell(portfolio, 999, 130.0).shares == 25
    assert portfolio.positions == {}
    _buy(portfolio, 10, 50.0)
    assert portfolio.avg_cost["X"] == pytest.approx(50.0)
    assert portfolio.cash == pytest.approx(10_000 - 1_000 - 3_600 + 40 * 130 - 500)


def test_new_entry_does_not_inherit_the_trailing_stop_of_the_last_one():
    """Else a re-entry after a fall is sold on its first bar."""
    portfolio = _portfolio(trailing_stop_pct=10.0)
    _buy(portfolio, 10, 100.0)
    portfolio.update_trailing_stops({"X": 200.0})
    assert portfolio.trailing_stops["X"] == pytest.approx(180.0)
    _sell(portfolio, 10, 180.0)
    _buy(portfolio, 10, 150.0)
    assert portfolio.trailing_stops["X"] == pytest.approx(135.0)
    assert portfolio.check_intrabar_exit("X", 150.0, 152.0, 149.0) is None


def test_exits_are_due_exactly_at_the_level():
    """AlphaLive also closes at the level itself, not only beyond it."""
    portfolio = _portfolio(stop_loss_pct=5.0, take_profit_pct=10.0)
    _buy(portfolio, 10, 100.0)
    stop, target = 100.0 * (1 - 0.05), 100.0 * (1 + 0.10)
    exit_ = portfolio.check_intrabar_exit

    assert exit_("X", 100.0, target - 0.01, stop + 0.01) is None
    assert exit_("X", 100.0, 101.0, stop)[1] == stop
    assert exit_("X", 100.0, target, 99.0)[1] == target
    reason, price = exit_("X", stop, 101.0, stop - 3)
    assert (reason[:9], price) == ("Stop-loss", stop)
    reason, price = exit_("X", target, target + 3, 99.0)
    assert (reason[:11], price) == ("Take-profit", target)

    assert portfolio.check_risk_overlay_exit("X", stop + 0.01) is None
    assert portfolio.check_risk_overlay_exit("X", target - 0.01) is None
    assert portfolio.check_risk_overlay_exit("X", stop).startswith("Stop-loss")
    assert portfolio.check_risk_overlay_exit("X", target).startswith("Take-profit")


def test_trailing_stop_on_the_close_is_due_exactly_at_the_level():
    portfolio = _portfolio(trailing_stop_pct=10.0)
    _buy(portfolio, 10, 100.0)
    level = portfolio.trailing_stops["X"]
    assert portfolio.check_trailing_stop_exit("X", level + 0.01) is None
    assert portfolio.check_trailing_stop_exit("X", level).startswith("Trailing stop")
    _sell(portfolio, 10, 90.0)
    assert portfolio.check_trailing_stop_exit("X", 1.0) is None


@pytest.mark.parametrize(
    "price, stop, expected",
    [
        (100.0, 98.0, 100),  # 2% of 10,000 = 200 at risk, 2 a share
        (100.0, 99.0, 100),  # 200 by risk, capped at 100% of the portfolio
        (100.0, 100.0, 0),  # no distance to the stop: no size
        (0.0, 1.0, 0),
    ],
)
def test_size_from_the_distance_to_the_stop(price, stop, expected):
    portfolio = _portfolio(max_loss_per_trade_pct=2.0)
    assert portfolio.calculate_position_size(price, stop, 10_000.0) == expected


def test_size_from_the_stop_is_capped_by_the_position_limit():
    portfolio = _portfolio(max_loss_per_trade_pct=2.0, max_position_pct=20.0)
    assert portfolio.calculate_position_size(100.0, 98.0, 10_000.0) == 20

"""Simple RSI Mean Reversion - Optimized for Daily Trading (1-3 trades/day).

NO BB confirmation, NO ADX filter, NO complex logic.
Just RSI with relaxed thresholds for frequent signals.

Note: AlphaLive does not currently register a distinct "rsi_simple"
strategy name of its own (see strategy_schema.py's RSISimpleParams
docstring, audit bug 3.8) - this class's params happen to match what
AlphaLive's rsi_mean_reversion implementation actually reads, but whether
that implementation should be backed by this class is a separate,
unresolved cross-repo parity decision. Do not assume live parity here.
"""

import pandas as pd

from ..base_strategy import BaseStrategy
from ..indicators import rsi_ewm
from ...utils.logger import setup_logger

logger = setup_logger("alphalab.strategy.rsi_simple")


class RSISimple(BaseStrategy):
    """Ultra-simple RSI mean reversion for frequent trading.

    Entry: RSI(period) < oversold (default 40)
    Exit: RSI(period) > overbought (default 60)

    No confirmation filters, no state machine, no extra logic.

    Target: 5-15 signals/month on daily bars, 1-3/day on 15Min bars.
    """

    name = "RSI_Simple"

    def validate_params(self):
        p = self.params
        p.setdefault("period", 14)
        p.setdefault("oversold", 40)  # Relaxed from 30
        p.setdefault("overbought", 60)  # Relaxed from 70

        if not (0 < p["oversold"] < p["overbought"] < 100):
            raise ValueError("Need 0 < oversold < overbought < 100")

        self._reject_unknown_params({"period", "oversold", "overbought"})

    def required_columns(self) -> list[str]:
        return ["Close"]

    def generate_signals_with_history(
        self, data: pd.DataFrame, history: pd.DataFrame
    ) -> pd.DataFrame:
        bars = pd.concat([history, data])
        return self.generate_signals(bars).iloc[len(history) :]

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        """Generate signals from a bare RSI threshold check.

        - BUY when RSI < oversold
        - SELL when RSI > overbought
        - HOLD otherwise

        No state machine, no extra filters.
        """
        p = self.params
        signals = self._init_signals_frame(data)

        rsi = rsi_ewm(data["Close"], p["period"])

        for i in range(len(data)):
            if pd.isna(rsi.iloc[i]):
                continue

            rsi_curr = rsi.iloc[i]

            # BUY: Oversold
            if rsi_curr < p["oversold"]:
                distance = p["oversold"] - rsi_curr
                confidence = min(1.0, distance / p["oversold"])

                signals.iloc[i, signals.columns.get_loc("signal")] = 1
                signals.iloc[i, signals.columns.get_loc("confidence")] = confidence
                signals.iloc[i, signals.columns.get_loc("reason")] = (
                    f"RSI oversold: {rsi_curr:.1f} < {p['oversold']}"
                )

            # SELL: Overbought
            elif rsi_curr > p["overbought"]:
                distance = rsi_curr - p["overbought"]
                confidence = min(1.0, distance / (100 - p["overbought"]))

                signals.iloc[i, signals.columns.get_loc("signal")] = -1
                signals.iloc[i, signals.columns.get_loc("confidence")] = confidence
                signals.iloc[i, signals.columns.get_loc("reason")] = (
                    f"RSI overbought: {rsi_curr:.1f} > {p['overbought']}"
                )

        total_signals = (signals["signal"] != 0).sum()
        logger.info(
            "%s generated %d signals on %d bars (%.1f%% signal rate)",
            self.name,
            total_signals,
            len(data),
            100 * total_signals / len(data) if len(data) > 0 else 0,
        )

        return signals

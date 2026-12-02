"""VWAP Mean Reversion strategy with RSI filter."""

import pandas as pd

from ..base_strategy import BaseStrategy
from ..indicators import rsi_ewm
from ...utils.logger import setup_logger

logger = setup_logger("alphalab.strategy.vwap_reversion")


class VWAPReversion(BaseStrategy):
    """Generate signals when price deviates significantly from VWAP.

    BUY: Price < VWAP - (deviation_threshold × std) AND RSI < oversold
    SELL: An open long returns to VWAP

    Uses rolling VWAP calculation and RSI confirmation to filter false signals.
    """

    name = "VWAP_Reversion"

    def validate_params(self):
        p = self.params
        p.setdefault("vwap_period", 20)
        p.setdefault("deviation_threshold", 2.0)
        p.setdefault("rsi_period", 14)
        p.setdefault("oversold", 30)
        # Kept for compatibility with saved parameter sets.
        p.setdefault("overbought", 70)
        p.setdefault("cooldown_days", 3)

        if not 5 <= p["vwap_period"] <= 50:
            raise ValueError("vwap_period must be between 5 and 50")
        if not 0.5 <= p["deviation_threshold"] <= 5.0:
            raise ValueError("deviation_threshold must be between 0.5 and 5.0")
        if not 5 <= p["rsi_period"] <= 30:
            raise ValueError("rsi_period must be between 5 and 30")
        if not 10 <= p["oversold"] <= 40:
            raise ValueError("oversold must be between 10 and 40")
        if not 60 <= p["overbought"] <= 90:
            raise ValueError("overbought must be between 60 and 90")
        if p["oversold"] >= p["overbought"]:
            raise ValueError("oversold must be less than overbought")
        if p["cooldown_days"] < 0:
            raise ValueError("cooldown_days must be >= 0")

        self._reject_unknown_params(
            {
                "vwap_period",
                "deviation_threshold",
                "rsi_period",
                "oversold",
                "overbought",
                "cooldown_days",
            }
        )

    def required_columns(self) -> list[str]:
        return ["Close", "High", "Low", "Volume", "RSI"]

    def generate_signals(self, data: pd.DataFrame) -> pd.DataFrame:
        """Generate mean reversion signals based on VWAP deviation."""
        return self._generate_signals(data, first_bar=0)

    def generate_signals_with_history(
        self, data: pd.DataFrame, history: pd.DataFrame
    ) -> pd.DataFrame:
        if history.empty:
            return self.generate_signals(data)
        return self._generate_signals(
            pd.concat([history, data]), first_bar=len(history)
        )

    def _generate_signals(self, data: pd.DataFrame, first_bar: int) -> pd.DataFrame:
        p = self.params
        period = p["vwap_period"]
        deviation = p["deviation_threshold"]
        oversold = p["oversold"]
        cooldown = p["cooldown_days"]

        signals = self._init_signals_frame(data)

        # Calculate rolling VWAP
        typical_price = (data["High"] + data["Low"] + data["Close"]) / 3
        vwap = (typical_price * data["Volume"]).rolling(period).sum() / data[
            "Volume"
        ].rolling(period).sum()

        # Calculate standard deviation of price from VWAP
        price_diff = data["Close"] - vwap
        vwap_std = price_diff.rolling(period).std()

        # Lower deviation band for long entries
        lower_band = vwap - (deviation * vwap_std)

        # Get RSI
        rsi = rsi_ewm(data["Close"], p["rsi_period"])

        in_position = False
        last_signal_idx = -cooldown - 1

        for i in range(max(first_bar, period), len(data)):
            idx = data.index[i]
            close = data["Close"].iloc[i]
            current_vwap = vwap.iloc[i]
            current_rsi = rsi.iloc[i]
            lower = lower_band.iloc[i]

            # Skip if any values are NaN
            if pd.isna([current_vwap, lower, current_rsi]).any():
                continue

            # Enforce cooldown
            if i - last_signal_idx <= cooldown:
                continue

            # No position: look for entry
            if not in_position:
                # BUY: Price below lower band AND RSI oversold
                if close < lower and current_rsi < oversold:
                    signals.loc[idx, "signal"] = 1
                    signals.loc[idx, "confidence"] = min(
                        1.0, (lower - close) / lower * 10
                    )
                    signals.loc[idx, "reason"] = (
                        f"Price {close:.2f} < VWAP lower {lower:.2f}, RSI {current_rsi:.1f}"
                    )
                    in_position = True
                    last_signal_idx = i

            # Long position: exit when price returns to VWAP
            elif close >= current_vwap:
                signals.loc[idx, "signal"] = -1
                signals.loc[idx, "confidence"] = 0.8
                signals.loc[idx, "reason"] = (
                    f"Exit long: price {close:.2f} returned to VWAP {current_vwap:.2f}"
                )
                in_position = False
                last_signal_idx = i

        return signals.iloc[first_bar:]

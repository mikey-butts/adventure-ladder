"""Probability estimators. Each returns our belief that a market resolves YES, or None.

The bot only trades where an estimator disagrees with the market price by more
than fees + min_edge, so the quality of these estimates is the whole game.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .models import Market


@dataclass(frozen=True)
class Estimate:
    prob_yes: float
    source: str
    note: str = ""


class ManualEstimator:
    """Researched estimates from a JSON file, keyed by market ticker:

        {"KXFOO-26NOV05-T3": {"prob_yes": 0.62, "note": "why", "expires": "2026-11-01"}}

    Entries past `expires` are ignored so stale research never drives a trade.
    """

    def __init__(self, path: str | Path, today: date | None = None):
        self.path = Path(path)
        self.today = today or date.today()
        self._entries = json.loads(self.path.read_text()) if self.path.exists() else {}

    def estimate(self, market: Market) -> Estimate | None:
        entry = self._entries.get(market.ticker)
        if not entry:
            return None
        expires = entry.get("expires")
        if expires and date.fromisoformat(expires) < self.today:
            return None
        prob = float(entry["prob_yes"])
        if not 0 < prob < 1:
            raise ValueError(f"{market.ticker}: prob_yes must be strictly between 0 and 1")
        return Estimate(prob, "manual", entry.get("note", ""))


class LongshotBiasEstimator:
    """Favorite-longshot bias: cheap contracts tend to resolve YES less often than their price implies.

    For a market whose YES midpoint p is below `threshold`, assume the true probability
    is p * (1 - shrink); symmetrically for p above 1 - threshold. This is a hypothesis
    to validate in paper trading, not a proven edge for any given market.
    """

    def __init__(self, threshold: float, shrink: float):
        self.threshold = threshold
        self.shrink = shrink

    def estimate(self, market: Market) -> Estimate | None:
        p = market.yes_mid
        if p is None:
            return None
        if p < self.threshold:
            q = p * (1 - self.shrink)
        elif p > 1 - self.threshold:
            q = 1 - (1 - p) * (1 - self.shrink)
        else:
            return None
        return Estimate(q, "longshot", f"mid {p:.3f} shaded to {q:.3f}")


class ChainEstimator:
    """Use the first estimator that has an opinion (put the most trusted first)."""

    def __init__(self, *estimators):
        self.estimators = estimators

    def estimate(self, market: Market) -> Estimate | None:
        for est in self.estimators:
            result = est.estimate(market)
            if result is not None:
                return result
        return None

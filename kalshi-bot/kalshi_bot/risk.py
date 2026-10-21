"""Hard risk limits. Every order passes through here; nothing else can override them."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .config import RiskConfig


@dataclass
class PortfolioState:
    cash_cents: int
    positions_cents: int                     # marked to market
    day_start_equity_cents: int
    exposure_by_event: dict[str, int] = field(default_factory=dict)  # cost basis
    open_positions: int = 0

    @property
    def equity_cents(self) -> int:
        return self.cash_cents + self.positions_cents

    @property
    def total_exposure_cents(self) -> int:
        return sum(self.exposure_by_event.values())


class RiskManager:
    def __init__(self, cfg: RiskConfig):
        self.cfg = cfg

    def halt_reason(self, s: PortfolioState) -> str | None:
        """A reason to stop opening new positions entirely, or None if trading may continue."""
        if s.equity_cents <= self.cfg.floor * 100:
            return f"equity ${s.equity_cents / 100:.2f} at or below floor ${self.cfg.floor:.2f}"
        day_loss = s.day_start_equity_cents - s.equity_cents
        if day_loss >= self.cfg.daily_loss_limit * 100:
            return f"down ${day_loss / 100:.2f} today (limit ${self.cfg.daily_loss_limit:.2f})"
        return None

    def cap_contracts(self, wanted: int, cost_cents: float, event_ticker: str,
                      is_new_position: bool, s: PortfolioState) -> tuple[int, str]:
        """Largest count <= wanted that respects every limit, and which limit bound it."""
        if wanted <= 0:
            return 0, "no edge"
        if is_new_position and s.open_positions >= self.cfg.max_open_positions:
            return 0, "max open positions"
        eq = s.equity_cents
        budgets = {
            "kelly size": wanted * cost_cents,
            "per-trade cap": self.cfg.max_trade_fraction * eq,
            "per-event cap": self.cfg.max_event_fraction * eq - s.exposure_by_event.get(event_ticker, 0),
            "total exposure cap": self.cfg.max_total_exposure_fraction * eq - s.total_exposure_cents,
            "cash": s.cash_cents,
        }
        binding = min(budgets, key=budgets.get)
        count = max(0, math.floor(budgets[binding] / cost_cents))
        return min(count, wanted), binding

"""Turn markets + probability estimates into ranked trade opportunities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import ScanConfig, StrategyConfig
from .estimators import Estimate
from .fees import fee_per_contract
from .models import Market


@dataclass(frozen=True)
class Opportunity:
    market: Market
    side: str            # "yes" or "no"
    price_cents: int     # ask we'd pay
    prob: float          # our probability that `side` wins
    edge: float          # prob - (price + fee) / 100, in dollars per contract
    estimate: Estimate

    @property
    def cost_cents(self) -> float:
        return self.price_cents + fee_per_contract(self.price_cents)


def passes_filters(m: Market, cfg: ScanConfig, now: datetime) -> bool:
    if not m.is_tradable or any(m.ticker.startswith(p) for p in cfg.exclude_ticker_prefixes):
        return False
    if m.volume_24h < cfg.min_volume_24h:
        return False
    if m.spread is None or m.spread > cfg.max_spread_cents:
        return False
    if m.close_time is None:
        return False
    left = m.close_time - now
    return timedelta(hours=cfg.min_hours_to_close) <= left <= timedelta(days=cfg.max_days_to_close)


def find_opportunities(markets, estimator, scan: ScanConfig, strat: StrategyConfig,
                       now: datetime) -> list[Opportunity]:
    opps = []
    for m in markets:
        if not passes_filters(m, scan, now):
            continue
        est = estimator.estimate(m)
        if est is None:
            continue
        for side, prob in (("yes", est.prob_yes), ("no", 1 - est.prob_yes)):
            ask = m.ask(side)
            if ask is None:
                continue
            edge = prob - (ask + fee_per_contract(ask, strat.fee_rate)) / 100
            if edge >= strat.min_edge:
                opps.append(Opportunity(m, side, ask, prob, edge, est))
    # Rank by expected return on capital, not raw edge, so cheap and expensive contracts compare fairly.
    opps.sort(key=lambda o: o.edge / (o.cost_cents / 100), reverse=True)
    return opps

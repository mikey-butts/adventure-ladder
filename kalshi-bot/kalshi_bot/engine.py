"""One trading cycle: scan, settle, mark to market, check limits, place orders."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from .config import Config
from .estimators import ChainEstimator, LongshotBiasEstimator, ManualEstimator
from .ledger import Ledger
from .models import Market
from .risk import PortfolioState, RiskManager
from .sizing import contracts_for
from .strategy import find_opportunities


def build_estimator(cfg: Config):
    chain = [ManualEstimator(cfg.strategy.estimates_file)]
    if cfg.strategy.use_longshot_bias:
        chain.append(LongshotBiasEstimator(cfg.strategy.longshot_threshold, cfg.strategy.longshot_shrink))
    return ChainEstimator(*chain)


def scan_markets(client, cfg: Config) -> dict[str, Market]:
    markets = {}
    for raw in client.iter_markets(status="open", max_pages=cfg.scan.max_pages):
        m = Market.from_api(raw)
        markets[m.ticker] = m
    return markets


def settle_positions(client, ledger: Ledger, markets: dict[str, Market], say) -> None:
    for pos in ledger.open_positions():
        m = markets.get(pos.ticker)
        if m is None:  # no longer in the open list, so look it up directly
            m = Market.from_api(client.get_market(pos.ticker))
            markets[pos.ticker] = m
        if m.result in ("yes", "no"):
            payout = pos.count * 100 if m.result == pos.side else 0
            ledger.record_settlement(pos, m.result, payout)
            say(f"SETTLED {pos.ticker} {pos.side.upper()} x{pos.count}: result {m.result}, "
                f"payout ${payout / 100:.2f} vs cost ${pos.cost_cents / 100:.2f}")


def portfolio_state(broker, ledger: Ledger, markets: dict[str, Market], now: datetime) -> PortfolioState:
    cash = broker.cash_cents()
    marked, exposure = 0, defaultdict(int)
    positions = ledger.open_positions()
    for pos in positions:
        m = markets.get(pos.ticker)
        bid = m.bid(pos.side) if m else None
        # Mark at the bid (what we could sell for); fall back to cost if the book is empty.
        marked += pos.count * bid if bid is not None else pos.cost_cents
        exposure[pos.event_ticker] += pos.cost_cents
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_equity = ledger.first_equity_since(day_start)
    if start_equity is None:
        start_equity = cash + marked
    return PortfolioState(cash, marked, start_equity, dict(exposure), len(positions))


def run_cycle(client, ledger: Ledger, broker, cfg: Config, now: datetime, say=print,
              place_orders: bool = True) -> dict:
    markets = scan_markets(client, cfg)
    settle_positions(client, ledger, markets, say)

    state = portfolio_state(broker, ledger, markets, now)
    ledger.record_equity(state.cash_cents, state.positions_cents, now)
    say(f"Equity ${state.equity_cents / 100:.2f} (cash ${state.cash_cents / 100:.2f}, "
        f"positions ${state.positions_cents / 100:.2f}, {state.open_positions} open); "
        f"scanned {len(markets)} markets")

    risk = RiskManager(cfg.risk)
    halt = risk.halt_reason(state)
    if halt:
        ledger.log("HALT", halt)
        say(f"HALTED: {halt}. No new positions.")
        return {"equity_cents": state.equity_cents, "orders": 0, "halted": halt}

    opps = find_opportunities(markets.values(), build_estimator(cfg), cfg.scan, cfg.strategy, now)
    say(f"{len(opps)} opportunities with edge >= {cfg.strategy.min_edge:.0%}")
    held = {(p.ticker, p.side) for p in ledger.open_positions()}
    orders = 0
    for opp in opps:
        if orders >= cfg.risk.max_orders_per_cycle:
            break
        m = opp.market
        wanted = contracts_for(state.equity_cents, opp.prob, opp.cost_cents, cfg.strategy.kelly_multiplier)
        is_new = (m.ticker, opp.side) not in held
        count, binding = risk.cap_contracts(wanted, opp.cost_cents, m.event_ticker, is_new, state)
        line = (f"{m.ticker} BUY {opp.side.upper()} @ {opp.price_cents}c  est {opp.prob:.2f}  "
                f"edge {opp.edge * 100:.1f}c  [{opp.estimate.source}]  size {count} (bound: {binding})")
        if count <= 0 or not place_orders:
            say("  " + line)
            continue
        filled = broker.buy(opp, count)
        say(f"  {line} -> filled {filled}")
        if filled > 0:
            orders += 1
            cost = round(filled * opp.cost_cents)
            state.cash_cents -= cost
            state.positions_cents += filled * (m.bid(opp.side) or opp.price_cents)
            state.exposure_by_event[m.event_ticker] = state.exposure_by_event.get(m.event_ticker, 0) + cost
            if is_new:
                state.open_positions += 1
                held.add((m.ticker, opp.side))
    return {"equity_cents": state.equity_cents, "orders": orders, "halted": None}

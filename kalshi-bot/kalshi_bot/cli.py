"""Command line: scan | run | report."""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from .broker import LiveBroker, PaperBroker
from .client import KalshiClient
from .config import Config
from .engine import run_cycle
from .ledger import Ledger, utcnow


def make_client(cfg: Config) -> KalshiClient:
    key_id = os.environ.get("KALSHI_KEY_ID")
    key_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH")
    pem = Path(key_path).read_bytes() if key_path else None
    return KalshiClient(env=cfg.env, key_id=key_id, private_key_pem=pem)


def check_live_allowed(cfg: Config, live_flag: bool) -> None:
    """Live orders need three independent switches, so real money never moves by accident."""
    if not live_flag:
        return
    missing = []
    if cfg.mode != "live":
        missing.append('mode = "live" in the config')
    if not cfg.live_trading_enabled:
        missing.append("live_trading_enabled = true in the config")
    if not os.environ.get("KALSHI_KEY_ID") or not os.environ.get("KALSHI_PRIVATE_KEY_PATH"):
        missing.append("KALSHI_KEY_ID and KALSHI_PRIVATE_KEY_PATH environment variables")
    if missing:
        raise SystemExit("Refusing to trade live. Missing: " + "; ".join(missing))


def setup(args):
    cfg = Config.load(args.config)
    live = getattr(args, "live", False)
    check_live_allowed(cfg, live)
    client = make_client(cfg)
    ledger = Ledger(Path(cfg.data_dir) / ("live.db" if live else "paper.db"))
    if live:
        broker = LiveBroker(client, ledger, cfg.strategy.fee_rate)
    else:
        broker = PaperBroker(client, ledger, round(cfg.starting_bankroll * 100), cfg.strategy.fee_rate)
    return cfg, client, ledger, broker


def cmd_scan(args) -> int:
    cfg, client, ledger, broker = setup(args)
    run_cycle(client, ledger, broker, cfg, utcnow(), place_orders=False)
    return 0


def cmd_run(args) -> int:
    cfg, client, ledger, broker = setup(args)
    mode = "LIVE" if args.live else "PAPER"
    while True:
        print(f"\n=== {mode} cycle {utcnow():%Y-%m-%d %H:%M:%S} UTC ===")
        try:
            result = run_cycle(client, ledger, broker, cfg, utcnow())
        except Exception as e:  # keep the loop alive through API hiccups, but record them
            ledger.log("ERROR", repr(e))
            print(f"Cycle failed: {e!r}")
            result = {}
        if not args.loop:
            return 0
        if result.get("halted") and "floor" in result["halted"]:
            print("Equity floor hit. Stopping the loop; review before restarting.")
            return 1
        time.sleep(args.interval)


def cmd_report(args) -> int:
    cfg = Config.load(args.config)
    ledger = Ledger(Path(cfg.data_dir) / ("live.db" if args.live else "paper.db"))
    db = ledger.db
    start = round(cfg.starting_bankroll * 100)
    last = db.execute("SELECT ts, cash_cents, positions_cents FROM equity ORDER BY ts DESC LIMIT 1").fetchone()
    if last:
        eq = last[1] + last[2]
        print(f"Equity ${eq / 100:.2f} as of {last[0][:16]} "
              f"({(eq - start) / start:+.1%} vs ${start / 100:.2f} start)")
        peak = db.execute("SELECT MAX(cash_cents + positions_cents) FROM equity").fetchone()[0]
        print(f"Peak ${peak / 100:.2f}, drawdown from peak {(peak - eq) / peak:.1%}")
    fills, contracts, spent = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(count),0), COALESCE(SUM(count*price_cents+fee_cents),0) FROM fills"
    ).fetchone()
    print(f"{fills} fills, {contracts} contracts, ${spent / 100:.2f} deployed")

    settled = ledger.realized_summary()
    if settled:
        wins = sum(1 for s in settled if s["payout"] > 0)
        pnl = sum(s["payout"] - s["cost"] for s in settled)
        avg_est = sum(s["est_prob"] for s in settled) / len(settled)
        print(f"{len(settled)} settled: {wins} won ({wins / len(settled):.0%}), "
              f"avg estimated win prob {avg_est:.0%}, realized P&L ${pnl / 100:+.2f}")
        by_source = {}
        for s in settled:
            by_source.setdefault(s["source"], []).append(s)
        for source, rows in by_source.items():
            src_pnl = sum(r["payout"] - r["cost"] for r in rows)
            print(f"  [{source}] {len(rows)} settled, P&L ${src_pnl / 100:+.2f}")
    open_pos = ledger.open_positions()
    if open_pos:
        print("Open positions:")
        for p in open_pos:
            print(f"  {p.ticker} {p.side.upper()} x{p.count}  cost ${p.cost_cents / 100:.2f}")
    for ts, level, msg in db.execute("SELECT * FROM events ORDER BY ts DESC LIMIT 5"):
        print(f"[{ts[:16]}] {level}: {msg}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="kalshi_bot", description="Kalshi prediction-market bot")
    p.add_argument("--config", default="config.toml")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("scan", help="list current opportunities without trading")
    s.set_defaults(func=cmd_scan)

    r = sub.add_parser("run", help="run trading cycles (paper unless --live)")
    r.add_argument("--loop", action="store_true", help="keep running every --interval seconds")
    r.add_argument("--interval", type=int, default=600)
    r.add_argument("--live", action="store_true", help="place real orders (also needs config + keys)")
    r.set_defaults(func=cmd_run)

    rep = sub.add_parser("report", help="P&L, win rate, open positions")
    rep.add_argument("--live", action="store_true", help="report on the live ledger")
    rep.set_defaults(func=cmd_report)

    args = p.parse_args(argv)
    return args.func(args)

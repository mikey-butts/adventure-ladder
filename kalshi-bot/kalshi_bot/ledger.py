"""SQLite record of every fill, settlement, equity snapshot, and notable event."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS fills (
    id INTEGER PRIMARY KEY, ts TEXT, ticker TEXT, event_ticker TEXT, title TEXT, side TEXT,
    count INTEGER, price_cents INTEGER, fee_cents INTEGER,
    est_prob REAL, edge REAL, source TEXT, note TEXT, order_id TEXT
);
CREATE TABLE IF NOT EXISTS settlements (
    id INTEGER PRIMARY KEY, ts TEXT, ticker TEXT, side TEXT, count INTEGER,
    result TEXT, payout_cents INTEGER
);
CREATE TABLE IF NOT EXISTS equity (ts TEXT, cash_cents INTEGER, positions_cents INTEGER);
CREATE TABLE IF NOT EXISTS events (ts TEXT, level TEXT, message TEXT);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Position:
    ticker: str
    event_ticker: str
    side: str
    count: int
    cost_cents: int  # price paid plus fees


class Ledger:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    def record_fill(self, opp, count: int, price_cents: int, fee_cents: int,
                    order_id: str = "", ts: datetime | None = None) -> None:
        m = opp.market
        with self.db:
            self.db.execute(
                "INSERT INTO fills (ts, ticker, event_ticker, title, side, count, price_cents, fee_cents,"
                " est_prob, edge, source, note, order_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ((ts or utcnow()).isoformat(), m.ticker, m.event_ticker, m.title, opp.side, count,
                 price_cents, fee_cents, opp.prob, opp.edge, opp.estimate.source, opp.estimate.note,
                 order_id),
            )

    def record_settlement(self, pos: Position, result: str, payout_cents: int) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO settlements (ts, ticker, side, count, result, payout_cents)"
                " VALUES (?,?,?,?,?,?)",
                (utcnow().isoformat(), pos.ticker, pos.side, pos.count, result, payout_cents),
            )

    def record_equity(self, cash_cents: int, positions_cents: int, ts: datetime | None = None) -> None:
        with self.db:
            self.db.execute("INSERT INTO equity VALUES (?,?,?)",
                            ((ts or utcnow()).isoformat(), cash_cents, positions_cents))

    def log(self, level: str, message: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO events VALUES (?,?,?)", (utcnow().isoformat(), level, message))

    def open_positions(self) -> list[Position]:
        rows = self.db.execute("""
            SELECT f.ticker, f.event_ticker, f.side, SUM(f.count), SUM(f.count * f.price_cents + f.fee_cents)
            FROM fills f
            WHERE NOT EXISTS (SELECT 1 FROM settlements s WHERE s.ticker = f.ticker AND s.side = f.side)
            GROUP BY f.ticker, f.side
        """).fetchall()
        return [Position(*r) for r in rows]

    def paper_cash_cents(self, starting_cents: int) -> int:
        spent = self.db.execute(
            "SELECT COALESCE(SUM(count * price_cents + fee_cents), 0) FROM fills").fetchone()[0]
        paid = self.db.execute("SELECT COALESCE(SUM(payout_cents), 0) FROM settlements").fetchone()[0]
        return starting_cents - spent + paid

    def first_equity_since(self, since: datetime) -> int | None:
        row = self.db.execute(
            "SELECT cash_cents + positions_cents FROM equity WHERE ts >= ? ORDER BY ts LIMIT 1",
            (since.isoformat(),)).fetchone()
        return row[0] if row else None

    def realized_summary(self) -> list[dict]:
        """Per settled position: cost vs payout, for win rate and calibration."""
        rows = self.db.execute("""
            SELECT s.ticker, s.side, s.result, s.payout_cents,
                   (SELECT SUM(count * price_cents + fee_cents) FROM fills f
                    WHERE f.ticker = s.ticker AND f.side = s.side),
                   (SELECT AVG(est_prob) FROM fills f WHERE f.ticker = s.ticker AND f.side = s.side),
                   (SELECT source FROM fills f WHERE f.ticker = s.ticker AND f.side = s.side LIMIT 1)
            FROM settlements s
        """).fetchall()
        return [dict(ticker=r[0], side=r[1], result=r[2], payout=r[3], cost=r[4], est_prob=r[5],
                     source=r[6]) for r in rows]

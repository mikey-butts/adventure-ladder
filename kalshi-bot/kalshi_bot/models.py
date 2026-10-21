"""Typed views over Kalshi API payloads. All prices are integer cents (1-99)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


def _cents(d: dict, key: str) -> int | None:
    """Read a price as cents, accepting either `key` (int cents) or `key_dollars` ("0.4500")."""
    v = d.get(key)
    if v is None and d.get(f"{key}_dollars") is not None:
        v = round(float(d[f"{key}_dollars"]) * 100)
    if v is None:
        return None
    v = int(v)
    # 0 / 100 mean "no resting orders on this side" rather than a real price.
    return v if 0 < v < 100 else None


def _time(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass(frozen=True)
class Market:
    ticker: str
    event_ticker: str
    title: str
    status: str
    yes_bid: int | None
    yes_ask: int | None
    no_bid: int | None
    no_ask: int | None
    volume_24h: int
    open_interest: int
    close_time: datetime | None
    result: str

    @classmethod
    def from_api(cls, d: dict) -> "Market":
        yes_bid, yes_ask = _cents(d, "yes_bid"), _cents(d, "yes_ask")
        no_bid, no_ask = _cents(d, "no_bid"), _cents(d, "no_ask")
        # A YES bid is a NO offer at the complementary price, and vice versa.
        if no_ask is None and yes_bid is not None:
            no_ask = 100 - yes_bid
        if no_bid is None and yes_ask is not None:
            no_bid = 100 - yes_ask
        return cls(
            ticker=d["ticker"],
            event_ticker=d.get("event_ticker", ""),
            title=d.get("title", ""),
            status=d.get("status", ""),
            yes_bid=yes_bid,
            yes_ask=yes_ask,
            no_bid=no_bid,
            no_ask=no_ask,
            volume_24h=int(d.get("volume_24h") or 0),
            open_interest=int(d.get("open_interest") or 0),
            close_time=_time(d.get("close_time")),
            result=(d.get("result") or "").lower(),
        )

    @property
    def is_tradable(self) -> bool:
        return self.status in ("active", "open")

    @property
    def yes_mid(self) -> float | None:
        """Midpoint YES probability (0-1), or None if either side of the book is empty."""
        if self.yes_bid is None or self.yes_ask is None:
            return None
        return (self.yes_bid + self.yes_ask) / 200

    @property
    def spread(self) -> int | None:
        if self.yes_bid is None or self.yes_ask is None:
            return None
        return self.yes_ask - self.yes_bid

    def ask(self, side: str) -> int | None:
        return self.yes_ask if side == "yes" else self.no_ask

    def bid(self, side: str) -> int | None:
        return self.yes_bid if side == "yes" else self.no_bid


def best_ask_depth(orderbook: dict, side: str) -> tuple[int, int] | None:
    """(price, quantity) at the best ask for `side`, derived from the opposite side's bids.

    Kalshi's orderbook lists only bids: {"yes": [[price, qty], ...], "no": [...]},
    ascending by price. Buying YES at P matches a NO bid at 100 - P.
    """
    other = "no" if side == "yes" else "yes"
    levels = orderbook.get(other)
    if levels is None and orderbook.get(f"{other}_dollars") is not None:
        levels = [[round(float(p) * 100), q] for p, q in orderbook[f"{other}_dollars"]]
    if not levels:
        return None
    price, qty = max(levels, key=lambda lvl: lvl[0])
    return 100 - int(price), int(qty)

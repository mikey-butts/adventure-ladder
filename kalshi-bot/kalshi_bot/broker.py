"""Order execution: a paper broker that simulates fills against the real book, and a live one."""

from __future__ import annotations

from .client import KalshiClient
from .fees import taker_fee_cents
from .ledger import Ledger
from .models import best_ask_depth


class PaperBroker:
    """Fills only the quantity resting at the best ask, at that price, so results aren't flattered."""

    def __init__(self, client: KalshiClient, ledger: Ledger, starting_cents: int, fee_rate: float):
        self.client, self.ledger = client, ledger
        self.starting_cents, self.fee_rate = starting_cents, fee_rate

    def cash_cents(self) -> int:
        return self.ledger.paper_cash_cents(self.starting_cents)

    def buy(self, opp, count: int) -> int:
        level = best_ask_depth(self.client.get_orderbook(opp.market.ticker), opp.side)
        if level is None or level[0] > opp.price_cents:
            return 0
        price, available = level
        filled = min(count, available)
        if filled > 0:
            self.ledger.record_fill(opp, filled, price, taker_fee_cents(price, filled, self.fee_rate),
                                    order_id="paper")
        return filled


class LiveBroker:
    """Sends immediate-or-cancel limit orders at our price, so we never pay more than we sized for."""

    def __init__(self, client: KalshiClient, ledger: Ledger, fee_rate: float):
        if not client.authenticated:
            raise RuntimeError("Live trading needs KALSHI_KEY_ID and KALSHI_PRIVATE_KEY_PATH")
        self.client, self.ledger, self.fee_rate = client, ledger, fee_rate

    def cash_cents(self) -> int:
        return self.client.get_balance_cents()

    def buy(self, opp, count: int) -> int:
        order = self.client.buy_limit_ioc(opp.market.ticker, opp.side, count, opp.price_cents)
        filled = int(order.get("fill_count") or order.get("taker_fill_count") or 0)
        if filled > 0:
            fill_cost = order.get("taker_fill_cost")
            price = round(int(fill_cost) / filled) if fill_cost else opp.price_cents
            fees = order.get("taker_fees")
            fee = int(fees) if fees is not None else taker_fee_cents(price, filled, self.fee_rate)
            self.ledger.record_fill(opp, filled, price, fee, order_id=order.get("order_id", ""))
        return filled

"""Kalshi trading fees.

Taker fee per order = ceil_to_cent(rate * contracts * P * (1 - P)), with P in dollars.
The general rate is 0.07; some series use a different rate, so it is configurable.
"""

import math


def taker_fee_cents(price_cents: int, count: int, rate: float = 0.07) -> int:
    p = price_cents / 100
    # round() first so float noise like 1.0000000002 doesn't bump a whole cent.
    return math.ceil(round(rate * count * p * (1 - p) * 100, 6))


def fee_per_contract(price_cents: int, rate: float = 0.07) -> float:
    """Un-rounded fee per contract in cents, for comparing edges before sizing."""
    p = price_cents / 100
    return rate * p * (1 - p) * 100

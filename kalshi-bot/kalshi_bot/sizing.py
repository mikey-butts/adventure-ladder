"""Position sizing via fractional Kelly for binary contracts."""

import math


def kelly_fraction(prob: float, cost_cents: float) -> float:
    """Fraction of bankroll to stake on a contract costing `cost_cents` that pays 100 with `prob`.

    For a $1 binary bought at cost c: f* = (q - c) / (1 - c). Zero if there's no edge.
    """
    c = cost_cents / 100
    if not 0 < c < 1:
        return 0.0
    return max(0.0, (prob - c) / (1 - c))


def contracts_for(bankroll_cents: int, prob: float, cost_cents: float, kelly_multiplier: float) -> int:
    stake = bankroll_cents * kelly_multiplier * kelly_fraction(prob, cost_cents)
    # Tolerance so float noise (0.6 - 0.5 = 0.0999...) doesn't drop a whole contract.
    return math.floor(stake / cost_cents + 1e-9) if cost_cents > 0 else 0

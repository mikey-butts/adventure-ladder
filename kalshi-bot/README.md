# Kalshi bot

Scans Kalshi markets, compares prices to our own probability estimates, and buys
contracts where the edge clears fees by a margin. It sizes positions with quarter
Kelly and runs behind hard risk limits. It runs in **paper mode** by default: real
market data and real order books, simulated fills, no money involved.

## Setup

```bash
cd kalshi-bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.toml config.toml
cp estimates.example.json estimates.json
python3 -m unittest discover -s tests
```

Python 3.11 or newer is required.

## Use

```bash
python3 -m kalshi_bot scan                         # show opportunities, trade nothing
python3 -m kalshi_bot run                          # one paper cycle
python3 -m kalshi_bot run --loop --interval 600    # paper trade every 10 minutes
python3 -m kalshi_bot report                       # equity, P&L, win rate by source, open positions
```

Scanning needs no account. Everything is logged to `data/paper.db` (SQLite).

## Where the edge comes from

The bot only trades where an estimator disagrees with the market price. The
estimators, in priority order:

1. **Manual research (`estimates.json`).** A probability for each specific ticker,
   with a note and an expiry date. This is the deep-research route: pick markets,
   research them (polls, base rates, sportsbook lines, official data releases), and
   write down a probability. Stale entries stop trading on their expiry date.
2. **Favorite-longshot bias.** Published research on Kalshi data found that cheap
   contracts tend to lose money for the people buying them. This estimator shades
   extreme prices toward that pattern. It is a hypothesis: the `report` command
   breaks out P&L by source so you can see whether it actually pays after fees and
   spreads.

To add another source (sportsbook odds, a forecasting model, poll averages), write
a class with `estimate(market) -> Estimate | None` and add it to `build_estimator`
in `kalshi_bot/engine.py`.

## Risk limits (`[risk]` in config)

- **Floor:** no new positions once equity drops to $600. The loop exits so a person
  can review what happened.
- **Daily loss limit:** pause for the rest of the UTC day after losing $100.
- **Position caps:** 5% of equity per order, 10% per event, 60% total exposure,
  20 open positions at most.
- **Execution:** orders are immediate-or-cancel limit orders at the price that was
  sized, so the bot never pays more than it planned. Paper fills only use the
  quantity actually resting at the best ask.

## Going live (only after paper results justify it)

Recommended bar: at least 2–4 weeks and about 30 settled paper trades, positive
P&L after fees, and win rates roughly matching the estimated probabilities.

1. Create an API key in Kalshi (Account → API Keys) and save the private key file
   somewhere outside this repo.
2. Test real order placement against Kalshi's demo exchange first: set `env = "demo"`
   and use a demo account key. The live order path has not yet been run against
   Kalshi's servers.
3. Turn on all three switches:
   ```bash
   export KALSHI_KEY_ID=...
   export KALSHI_PRIVATE_KEY_PATH=~/kalshi-key.pem
   # in config.toml: mode = "live", live_trading_enabled = true
   python3 -m kalshi_bot run --live --loop
   ```
   Without all three, the bot refuses to place orders.
4. Run it somewhere that stays on, like a small VPS, inside `tmux` or `systemd`.
   Check `python3 -m kalshi_bot report --live` daily.

## Limitations

- Positions are held until the market settles. There is no early selling yet.
- Settlement handles yes/no results only. Voided or scalar results are left open
  and need checking by hand.
- Paper fills assume you are first in line at the best ask, which is somewhat
  optimistic in fast markets.

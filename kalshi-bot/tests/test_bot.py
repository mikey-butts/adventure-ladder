import base64
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from kalshi_bot.broker import PaperBroker
from kalshi_bot.cli import check_live_allowed
from kalshi_bot.client import KalshiClient
from kalshi_bot.config import Config, RiskConfig, ScanConfig, StrategyConfig
from kalshi_bot.engine import run_cycle
from kalshi_bot.estimators import Estimate, LongshotBiasEstimator, ManualEstimator
from kalshi_bot.fees import taker_fee_cents
from kalshi_bot.ledger import Ledger
from kalshi_bot.models import Market, best_ask_depth
from kalshi_bot.risk import PortfolioState, RiskManager
from kalshi_bot.sizing import contracts_for, kelly_fraction
from kalshi_bot.strategy import find_opportunities

NOW = datetime(2026, 10, 21, 12, tzinfo=timezone.utc)


def raw_market(ticker="KXTEST-1", yes_bid=40, yes_ask=42, volume_24h=5000, days=5,
               status="active", result="", event="KXTEST"):
    return {"ticker": ticker, "event_ticker": event, "title": ticker, "status": status,
            "yes_bid": yes_bid, "yes_ask": yes_ask, "volume_24h": volume_24h, "open_interest": 100,
            "close_time": (NOW + timedelta(days=days)).isoformat().replace("+00:00", "Z"),
            "result": result}


class FakeClient:
    def __init__(self, markets, depth=1000):
        self.markets = {m["ticker"]: m for m in markets}
        self.depth = depth

    def iter_markets(self, status="open", max_pages=20):
        return [m for m in self.markets.values() if m["status"] == "active"]

    def get_market(self, ticker):
        return self.markets[ticker]

    def get_orderbook(self, ticker):
        m = self.markets[ticker]
        # YES bids at yes_bid, NO bids at 100 - yes_ask (so the YES ask is yes_ask).
        return {"yes": [[m["yes_bid"], self.depth]], "no": [[100 - m["yes_ask"], self.depth]]}


class TestPricing(unittest.TestCase):
    def test_market_parses_cents_and_dollars(self):
        m = Market.from_api(raw_market(yes_bid=40, yes_ask=42))
        self.assertEqual((m.no_bid, m.no_ask), (58, 60))
        d = raw_market()
        del d["yes_bid"], d["yes_ask"]
        d.update(yes_bid_dollars="0.4000", yes_ask_dollars="0.4200")
        self.assertEqual(Market.from_api(d).yes_ask, 42)

    def test_empty_book_side_is_none(self):
        m = Market.from_api(raw_market(yes_bid=0, yes_ask=100))
        self.assertIsNone(m.yes_mid)

    def test_best_ask_depth_from_opposite_bids(self):
        book = {"yes": [[30, 5], [40, 10]], "no": [[55, 7], [58, 3]]}
        self.assertEqual(best_ask_depth(book, "yes"), (42, 3))
        self.assertEqual(best_ask_depth(book, "no"), (60, 10))
        self.assertIsNone(best_ask_depth({"yes": [], "no": []}, "yes"))

    def test_taker_fee(self):
        # 0.07 * 100 * 0.5 * 0.5 = $1.75
        self.assertEqual(taker_fee_cents(50, 100), 175)
        # 0.07 * 1 * 0.5 * 0.5 = 1.75c rounds up to 2c
        self.assertEqual(taker_fee_cents(50, 1), 2)

    def test_kelly(self):
        self.assertAlmostEqual(kelly_fraction(0.6, 50), 0.2)
        self.assertEqual(kelly_fraction(0.4, 50), 0.0)
        # $1000 bankroll, quarter Kelly of 0.2 = $50 at 50c = 100 contracts
        self.assertEqual(contracts_for(100_000, 0.6, 50, 0.25), 100)


class TestEstimators(unittest.TestCase):
    def test_manual_respects_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "e.json"
            p.write_text(json.dumps({
                "A": {"prob_yes": 0.7, "expires": "2026-12-01"},
                "B": {"prob_yes": 0.7, "expires": "2026-01-01"},
            }))
            est = ManualEstimator(p, today=date(2026, 10, 21))
            self.assertEqual(est.estimate(Market.from_api(raw_market("A"))).prob_yes, 0.7)
            self.assertIsNone(est.estimate(Market.from_api(raw_market("B"))))

    def test_longshot_only_at_extremes(self):
        est = LongshotBiasEstimator(threshold=0.10, shrink=0.5)
        self.assertAlmostEqual(est.estimate(Market.from_api(raw_market(yes_bid=4, yes_ask=6))).prob_yes, 0.025)
        self.assertAlmostEqual(est.estimate(Market.from_api(raw_market(yes_bid=94, yes_ask=96))).prob_yes, 0.975)
        self.assertIsNone(est.estimate(Market.from_api(raw_market(yes_bid=40, yes_ask=42))))


class FixedEstimator:
    def __init__(self, prob):
        self.prob = prob

    def estimate(self, m):
        return Estimate(self.prob, "test")


class TestStrategy(unittest.TestCase):
    def test_picks_side_with_edge_net_of_fees(self):
        markets = [Market.from_api(raw_market(yes_bid=40, yes_ask=42))]
        opps = find_opportunities(markets, FixedEstimator(0.55), ScanConfig(), StrategyConfig(), NOW)
        self.assertEqual([o.side for o in opps], ["yes"])
        opps = find_opportunities(markets, FixedEstimator(0.30), ScanConfig(), StrategyConfig(), NOW)
        self.assertEqual([o.side for o in opps], ["no"])
        # 0.44 vs 42c ask + ~1.7c fee: not enough edge
        self.assertEqual(find_opportunities(markets, FixedEstimator(0.44), ScanConfig(), StrategyConfig(), NOW), [])

    def test_filters(self):
        cases = [raw_market(volume_24h=10), raw_market(yes_bid=30, yes_ask=45), raw_market(days=90),
                 raw_market(ticker="KXMVE-PARLAY")]
        markets = [Market.from_api(c) for c in cases]
        self.assertEqual(find_opportunities(markets, FixedEstimator(0.9), ScanConfig(), StrategyConfig(), NOW), [])


class TestRisk(unittest.TestCase):
    def state(self, **kw):
        base = dict(cash_cents=100_000, positions_cents=0, day_start_equity_cents=100_000)
        base.update(kw)
        return PortfolioState(**base)

    def test_halts(self):
        rm = RiskManager(RiskConfig(floor=600, daily_loss_limit=100))
        self.assertIsNone(rm.halt_reason(self.state()))
        self.assertIn("floor", rm.halt_reason(self.state(cash_cents=60_000, day_start_equity_cents=60_000)))
        self.assertIn("today", rm.halt_reason(self.state(cash_cents=89_000)))

    def test_caps(self):
        rm = RiskManager(RiskConfig(max_trade_fraction=0.05, max_event_fraction=0.10, max_open_positions=2))
        # Wants 1000 contracts at 50c = $500, per-trade cap is $50
        self.assertEqual(rm.cap_contracts(1000, 50, "E", True, self.state()), (100, "per-trade cap"))
        # Already $80 in this event, event cap $100 leaves $20
        s = self.state(exposure_by_event={"E": 8_000})
        self.assertEqual(rm.cap_contracts(1000, 50, "E", True, s), (40, "per-event cap"))
        self.assertEqual(rm.cap_contracts(10, 50, "E", True, self.state(open_positions=2))[0], 0)


class TestLiveGate(unittest.TestCase):
    def test_refuses_without_all_switches(self):
        with self.assertRaises(SystemExit):
            check_live_allowed(Config(mode="live", live_trading_enabled=False), True)
        with self.assertRaises(SystemExit):
            check_live_allowed(Config(mode="paper", live_trading_enabled=True), True)
        check_live_allowed(Config(), False)  # paper never needs the gate

    def test_config_rejects_unknown_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text("[risk]\nfloor_typo = 1\n")
            with self.assertRaises(ValueError):
                Config.load(p)


class TestSigning(unittest.TestCase):
    def test_signature_verifies(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        client = KalshiClient(key_id="k", private_key_pem=pem)
        sig = client.sign("GET", "/trade-api/v2/portfolio/balance", "1700000000000")
        key.public_key().verify(
            base64.b64decode(sig), b"1700000000000GET/trade-api/v2/portfolio/balance",
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256())


class TestPaperCycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "est.json").write_text(json.dumps({"KXTEST-1": {"prob_yes": 0.60}}))
        self.cfg = Config(data_dir=str(d))
        self.cfg.strategy.estimates_file = str(d / "est.json")
        self.cfg.strategy.use_longshot_bias = False
        self.ledger = Ledger(d / "paper.db")
        self.out = []

    def tearDown(self):
        self.ledger.db.close()
        self.tmp.cleanup()

    def test_buy_then_settle(self):
        client = FakeClient([raw_market(yes_bid=40, yes_ask=42)])
        broker = PaperBroker(client, self.ledger, 100_000, 0.07)
        res = run_cycle(client, self.ledger, broker, self.cfg, NOW, say=self.out.append)
        self.assertEqual(res["orders"], 1)
        [pos] = self.ledger.open_positions()
        self.assertEqual(pos.side, "yes")
        # Capped at 5% of $1000 = $50 including fees
        self.assertLessEqual(pos.cost_cents, 5_000)
        self.assertEqual(broker.cash_cents(), 100_000 - pos.cost_cents)

        # Second cycle shouldn't exceed the per-event cap of $100 in total
        run_cycle(client, self.ledger, broker, self.cfg, NOW, say=self.out.append)
        self.assertLessEqual(self.ledger.open_positions()[0].cost_cents, 10_000)

        client.markets["KXTEST-1"].update(status="settled", result="yes")
        held = self.ledger.open_positions()[0]
        run_cycle(client, self.ledger, broker, self.cfg, NOW, say=self.out.append)
        self.assertEqual(self.ledger.open_positions(), [])
        self.assertEqual(broker.cash_cents(), 100_000 - held.cost_cents + held.count * 100)

    def test_paper_fill_limited_by_book_depth(self):
        client = FakeClient([raw_market(yes_bid=40, yes_ask=42)], depth=7)
        broker = PaperBroker(client, self.ledger, 100_000, 0.07)
        run_cycle(client, self.ledger, broker, self.cfg, NOW, say=self.out.append)
        self.assertEqual(self.ledger.open_positions()[0].count, 7)

    def test_halts_below_floor(self):
        client = FakeClient([raw_market()])
        broker = PaperBroker(client, self.ledger, 50_000, 0.07)
        res = run_cycle(client, self.ledger, broker, self.cfg, NOW, say=self.out.append)
        self.assertIn("floor", res["halted"])
        self.assertEqual(self.ledger.open_positions(), [])


if __name__ == "__main__":
    unittest.main()

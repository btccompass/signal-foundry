import json, os, shutil, sys, tempfile, unittest
import numpy as np, pandas as pd
os.environ.pop("GITHUB_STEP_SUMMARY", None)          # simulated results must never appear in the real run report
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
from engine import collect, intel, validate

class History(unittest.TestCase):
    @classmethod
    def setUpClass(c): c.d = validate.load()
    def test_data(self):
        d = self.d; self.assertTrue((d.index.to_series().diff().dropna().dt.days == 1).all(), "missing or repeated days"); self.assertTrue((d.close > 0).all())
    def test_no_lookahead(self):
        """Hiding the future must not change any past decision."""
        cut = "2021-05-19"; a = validate.strategies(self.d); b = validate.strategies(self.d.loc[:cut])
        for k in a: pd.testing.assert_series_equal(a[k][2].loc[:"2021-05-15"], b[k][2].loc[:"2021-05-15"], check_names=False, check_freq=False)
    def test_buy_hold_matches_price(self):
        c = self.d.close; r = validate.run(c, pd.Series(1.0, c.index), "2019-01-01", "2020-12-31")
        want = (c["2020-12-31"] / c["2018-12-31"] * (1 - validate.COST) - 1) * 100
        self.assertAlmostEqual(r["total_return_pct"], want, delta=.5)
    def test_fill_is_one_day_late(self):
        c = pd.Series([100, 100, 200, 200, 200.], pd.date_range("2020-01-01", periods=5)); w = pd.Series([0, 1, 1, 1, 1.], c.index)
        self.assertLess(validate.run(c, w, "2020-01-01")["total_return_pct"], 0)      # signal at 100, filled at 200: no gain

class Ledger(unittest.TestCase):
    def test_scoring(self):
        p = pd.Series([100, 90, 120.], pd.date_range("2026-01-01", periods=3)); f = lambda t, l, due: dict(made="2026-01-01", due=due, status="open", rule=dict(type=t, level=l))
        out = intel.score([f("close_below", 95, "2026-02-01"), f("stays_above", 95, "2026-02-01"), f("close_above", 130, "2026-01-03"), f("close_above", 130, "2026-02-01"), f("stays_below", 130, "2026-01-03")], p)
        self.assertEqual([x["status"] for x in out], ["correct", "wrong", "wrong", "open", "correct"])

class Macro(unittest.TestCase):
    def test_three_months_means_three_months(self):
        """A weekly or daily series must be compared by date, not by number of rows."""
        d = validate.load(); d = d.loc[:"2026-12-24"]; now = pd.Timestamp("2026-12-25"); i = pd.bdate_range("2025-01-01", "2026-12-24")
        s = pd.Series(100.0, i); s.loc["2026-12-15":] = 90; s.loc[:"2026-10-01"] = 80      # lower than 13 days ago, higher than 91 days ago
        m = {"net_liquidity": s}; o = intel.observations(d.close, "x", m, now); r = json.load(open(f"{ROOT}/data/strategies.json"))
        t = " ".join(x["text"] for x in intel.thesis(o, d.close, m, r)["evidence_for_upside"]); self.assertIn("Net dollar liquidity is higher than three months ago", t)

class Pipeline(unittest.TestCase):
    """The whole live path against simulated source replies, in a temporary copy of the project."""
    def setUp(self):
        self.t = tempfile.mkdtemp(); self.r = f"{self.t}/r"; shutil.copytree(ROOT, self.r, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        for f in ("data/latest.json", "data/observations.csv", "data/alerts.json"):
            if os.path.exists(f"{self.r}/{f}"): os.remove(f"{self.r}/{f}")
        import run; self.run_mod = run; self.keep = (run.R, collect.ROOT, validate.ROOT, collect.get, collect.time.sleep)
        run.R = collect.ROOT = validate.ROOT = self.r; collect.time.sleep = lambda s: None
        h = f"{self.r}/data/history/btc_daily.csv"; d = pd.read_csv(h, dtype={"date": str}); d = d[d.date <= "2026-12-24"]; d.to_csv(h, index=False)
        d = d.reset_index(drop=True); self.last = pd.Timestamp(d.date.iloc[-1]); self.px = float(d.close.iloc[-1]); self.mv = d
    def tearDown(self):
        r = self.run_mod; r.R, collect.ROOT, validate.ROOT, collect.get, collect.time.sleep = self.keep; shutil.rmtree(self.t)
    def fake(self, now, price, mvrv, down=()):
        days = pd.date_range(end=now.normalize() - pd.Timedelta(days=1), periods=900); ms = lambda t: int(t.timestamp() * 1000)
        class Rp:
            def __init__(s, text="", j=None): s.text = text; s.content = text.encode(); s._j = j
            def json(s): return s._j
        def get(url, tries=3):
            if any(x in url for x in down): raise RuntimeError("HTTP 451")
            if "binance.vision" in url: return Rp(j=[[ms(t), "0", "0", "0", str(price)] for t in pd.date_range(self.last + pd.Timedelta(days=1), now.normalize())])
            if "coinbase" in url: return Rp(j=[[int(t.timestamp()), 0, 0, 0, price] for t in days[-5:]])
            if "fredgraph" in url:
                sid = url.split("id=")[1]; return Rp(f"observation_date,{sid}\n" + "\n".join(f"{t.date()},{'.' if i % 50 == 7 else 100 + np.sin(i / 9)}" for i, t in enumerate(days)))
            if "explore21" in url:
                n, col, v = next(x for x in (("mvrv-ratio", "mvrv_ratio", mvrv), ("z-score", "mvrv_z_score", 0), ("realized-price", "realized_price_usd", price / mvrv), ("puell", "puell_multiple", .5), ("bitcoin-price", "btc_close_usd", price)) if x[0] in url)
                return Rp(f"date,{col}\n" + "\n".join(f"{t.date()},{v}" for t in days))
            if "fng" in url: return Rp(j=dict(data=[dict(timestamp=str(int(t.timestamp())), value="15") for t in days]))
            if "funding-rate-history" in url: return Rp(j=dict(data=[dict(fundingTime=str(ms(t)), fundingRate="-0.0001") for t in days[-90:]]))
            if "open-interest" in url: return Rp(j=dict(data=[dict(ts=str(ms(now)), oiCcy="30000")]))
            if "deribit" in url: return Rp(j=dict(result=dict(data=[[ms(t), 1, 1, 1, 55] for t in days])))
            if "stablecoincharts" in url: return Rp(j=[dict(date=str(int(t.timestamp())), totalCirculatingUSD=dict(peggedUSD=3e11)) for t in days])
            return Rp("<rss><channel><item><title>T</title><link>L</link></item></channel></rss>")
        collect.get = get
    def test_all_sources_then_change_then_outage(self):
        t = self.last + pd.Timedelta(days=2, minutes=23); self.fake(t, self.px, .99); a = self.run_mod.main(now=t)
        self.assertTrue(all(v.startswith("ok") for v in a["sources"].values()), a["sources"]); self.assertEqual(a["changes"], []); self.assertEqual(a["thesis"]["missing"], [])
        self.assertEqual(a["observations"]["btc"]["as_of"], str((t.normalize() - pd.Timedelta(days=1)).date()))
        t2 = t + pd.Timedelta(days=1); self.fake(t2, self.px * 1.6, 1.5); h = self.run_mod.pd; b = self.run_mod.main(now=t2)
        text = " ".join(c["text"] for c in b["changes"]); self.assertIn("MVRV crossed above 1", text); self.assertIn("closed above its 200-day", text); self.assertIn("thesis changed", text)
        self.assertTrue(any(f.endswith("-change.md") and str(t2.date()) in f for f in os.listdir(f"{self.r}/drafts")))
        t3 = t2 + pd.Timedelta(days=1); self.fake(t3, self.px * 1.6, 1.5, down=("binance", "fred", "okx", "alternative")); c = self.run_mod.main(now=t3)
        self.assertIn("coinbase", c["sources"]["btc"]); self.assertIn("Macro and liquidity", c["thesis"]["missing"]); self.assertTrue(any(x["level"] == "data" for x in c["changes"]))
        n = sum(1 for _ in open(f"{self.r}/data/observations.csv")); self.run_mod.main(now=t3); self.assertEqual(n, sum(1 for _ in open(f"{self.r}/data/observations.csv")))
    def test_no_price_anywhere(self):
        t = self.last + pd.Timedelta(days=6); self.fake(t, self.px, .99, down=("binance", "coinbase", "bitcoin-price"))
        with self.assertRaises(SystemExit): self.run_mod.main(now=t)
        o = json.load(open(f"{self.r}/data/latest.json")); self.assertEqual(o["thesis"]["confidence"], "Low"); self.assertEqual(o["observations"]["btc"]["quality"], "stale")

if __name__ == "__main__": unittest.main()

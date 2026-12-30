import json, os, shutil, sys, tempfile, unittest
import numpy as np, pandas as pd
os.environ.pop("GITHUB_STEP_SUMMARY", None)          # simulated results must never appear in the real run report
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
import trader
from engine import brief, collect, intel, plan, safety, swing, validate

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

class Plan(unittest.TestCase):
    def run_plan(self, start, price, votes, trend):
        i = pd.date_range(start, periods=len(price)); v = pd.DataFrame(votes, i, ["value", "risk"])
        return plan.simulate(pd.Series(price, i, dtype=float), v, pd.Series(trend, i, dtype=float))
    def test_holds_through_weak_patch(self):
        n = (0, 0); o, t, pend, hot, pat, cur = self.run_plan("2027-01-01", [10, 11, 20, 30, 25, 24, 31, 32], [(10, 0), n, n, (0, 5), n, n, n, n], [0, 1, 1, 1, 0, 0, 1, 1])
        self.assertEqual([(x["i"], x["side"]) for x in t], [(1, "buy")]); self.assertEqual([(p["start"], p["end"]) for p in pat], [(4, 6)]); self.assertIsNone(cur)
    def test_sells_on_trend_break_in_season(self):
        n = (0, 0); o, t, *_ = self.run_plan("2029-09-28", [10, 11, 12, 13, 14, 13, 12], [(10, 0)] + [n] * 6, [1, 1, 1, 1, 0, 0, 0]); self.assertEqual([(x["i"], x["side"]) for x in t], [(1, "buy"), (5, "sell")])
    def test_always_sells_by_year_end_and_does_not_rebuy_in_season(self):
        o, t, pend, *_ = self.run_plan("2029-09-28", list(range(10, 110)), [(10, 0)] * 100, [1] * 100); i = pd.date_range("2029-09-28", periods=100)
        self.assertEqual([(str(i[x["i"]].date()), x["side"]) for x in t], [("2029-09-29", "buy"), ("2030-01-01", "sell"), ("2030-01-02", "buy")])
    def test_past_decisions_ignore_the_future(self):
        c, v, up, *_ = plan.load(); full = [x for x in plan.simulate(c, v, up)[1] if c.index[x["i"]] <= pd.Timestamp("2021-06-01")]
        k = c.index <= "2021-06-01"; self.assertEqual(full, plan.simulate(c[k], v[k], up[k])[1])
    def test_known_history(self):
        c, v, up, *_ = plan.load(); r = plan.simulate(c, v, up); t = [(str(c.index[x["i"]].date()), x["side"]) for x in r[1] if c.index[x["i"]] < pd.Timestamp("2026-12-24")]
        self.assertEqual(t, [("2011-10-22", "buy"), ("2013-10-03", "sell"), ("2014-10-08", "buy"), ("2018-01-01", "sell"), ("2018-11-21", "buy"), ("2021-12-05", "sell"), ("2022-06-14", "buy"), ("2025-10-16", "sell"), ("2026-12-04", "buy")])
        self.assertEqual([c.index[p["start"]].year for p in r[4]][:5], [2013, 2019, 2021, 2024, 2025])
    def short(self, price, own, avg=100.):
        i = pd.date_range("2030-01-01", periods=len(price)); return plan.simulate_short(pd.Series(price, i, dtype=float), pd.Series(own, i, dtype=float), pd.Series(avg, i, dtype=float))
    def test_short_waits_for_the_average_and_ends_with_the_buy(self):
        out, cur, pend, armed = self.short([120, 120, 110, 95, 90, 70, 60, 65], [1, 0, 0, 0, 0, 0, 1, 1]); self.assertEqual([(q["i"], q["price"], q["end"], q["why"]) for q in out], [(4, 90, 6, "plan bought")]); self.assertIsNone(cur); self.assertFalse(armed)
    def test_short_stop_and_only_one_a_cycle(self):
        out, cur, *_ = self.short([120, 95, 90, 109, 112, 80, 70], [1, 0, 0, 0, 0, 0, 0]); self.assertEqual([(q["i"], q["end"], q["end_price"], q["why"]) for q in out], [(2, 4, 112, "stop")]); self.assertIsNone(cur)
    def test_no_short_before_the_first_sell(self): self.assertEqual(self.short([90, 80, 70], [0, 0, 0])[:2], ([], None))
    def test_short_history_and_no_lookahead(self):
        c, v, up, *_ = plan.load(); f = validate.load().close; own = plan.simulate(c, v, up)[0]; go = lambda k: plan.simulate_short(c[:k], own[:k], f[:k].rolling(plan.SHORT_AVERAGE).mean())
        full = go("2026-12-24"); self.assertEqual([str(c.index[q["i"]].date()) for q in full[0]], ["2014-02-08", "2018-01-23", "2021-12-06", "2025-10-17"]); self.assertTrue(all(q["end_price"] < q["price"] and q["why"] == "plan bought" for q in full[0]))
        self.assertEqual(go("2018-06-30")[1]["i"], full[0][1]["i"]); h = plan.heat(f); pd.testing.assert_series_equal(plan.heat(f[:"2021-02-10"]).hot, h.hot[:"2021-02-10"], check_freq=False)
    def test_short_money(self):
        i = pd.date_range("2030-01-01", periods=2); g = plan.short_factor(pd.Series([100., 50.], i), [dict(i=0, price=100., end=1)]).prod(); self.assertAlmostEqual(g, 1 + plan.SHORT_SHARE * (.5 - 2 * validate.COST - .05 / 365.25), places=9)
    def test_half_sell_history_and_no_lookahead(self):
        c, v, up, *_ = plan.load(); f = validate.load().close; own = plan.simulate(c, v, up)[0]; go = lambda k: plan.simulate_trim(c[:k], own[:k], f[:k], plan.heat(f[:k]).hot)
        full = go("2026-12-24")[0]; self.assertEqual([(str(c.index[q["i"]].date()), q["why"]) for q in full], [("2012-08-20", "new high"), ("2013-04-12", "oversold"), ("2017-07-11", "oversold"), ("2017-09-14", "new high"), ("2019-07-17", "oversold"), ("2021-04-22", "oversold"), ("2024-04-14", "oversold")])
        self.assertEqual(go("2021-05-01")[1]["i"], full[5]["i"]); self.assertEqual(go("2021-04-21")[2], "sell")
    def test_cycles_pair_each_long_with_its_short(self):
        i = pd.date_range("2030-01-01", periods=4); e = pd.Series([1., 3., 3.3, 3.3], i); T = [dict(date=str(d.date())) for d in i[:3]]; q = dict(opened="2030-01-02")
        self.assertEqual(plan.cycles(e, T, [q]), [dict(long_x=3.0, short_x=1.1, both_x=3.3, short=q)])
    def test_live_readings_keep_last_value_when_a_source_fails(self):
        import live
        b = live.block(dict(mvrv=1.2, dom=60.0), dict(mvrv="0.95", fng="80", dom="55", m2="6"), pd.Timestamp("2030-01-01 05:00"))
        self.assertEqual((b["buy_votes"], b["sell_votes"], b["kept"]), (2, 1, ["fng", "m2"]))
    def test_extra_waits_a_day_and_leaves_with_the_plan(self):
        ix = pd.date_range('2024-01-01', periods=8); c = pd.Series([10, 12, 12, 9, 12, 12, 12, 12.], ix); own = pd.Series([1, 1, 1, 1, 1, 1, 0, 0.], ix); avg = pd.Series(10.5, ix)
        held, want = plan.simulate_extra(c, own, np.zeros(8, bool), avg); self.assertEqual(held.astype(int).tolist(), [0, 0, 1, 1, 0, 1, 0, 0]); self.assertFalse(want)
        held, _ = plan.simulate_extra(c, own, np.array([0, 0, 1, 1, 0, 0, 0, 0]), avg); self.assertEqual(held.astype(int).tolist(), [0, 0, 0, 0, 0, 1, 0, 0])
        flat = pd.Series(1.0, ix); g = plan.extra_growth(pd.Series([10, 10, 11, 11.], ix[:4]), flat[:4], np.array([0, 1, 0, 0], bool)); self.assertAlmostEqual(g.iloc[-1], 1 + .5 * (.1 - .12 / 365.25 - .0015 - .0015 * 1.1))
    def test_extra_is_borrowed_once_and_not_topped_up(self):
        ix = pd.date_range('2024-01-01', periods=5); c = pd.Series([10, 10, 20, 40, 40.], ix); g = plan.extra_growth(c, c / 10, np.array([0, 1, 1, 0, 0], bool))
        self.assertAlmostEqual(g.iloc[-1], 4 + .5 * (3 - .12 * 2 / 365.25 - .0015 * 5)); self.assertAlmostEqual(g.iloc[2], 2 + .5 * (1 - .12 / 365.25 - .0015))
    def test_a_reading_never_rounds_onto_its_limit(self):
        self.assertEqual([plan.shown('{:.2f}', x, (1, 2.5)) for x in (.99757, 1.0, .61)], ['0.998', '1.00', '0.61']); self.assertEqual(plan.shown('{:.2f}', -.0024, (0, .7)), '-0.002'); self.assertEqual(plan.shown('{:.0f}%', 57.6, (-58, -42)), '57.6%')
    def test_extra_comparison_matches_its_parts(self):
        ix = pd.date_range('2014-12-31', '2024-01-10'); c = pd.Series(np.linspace(100, 300, len(ix)), ix); e = c / c.iloc[0]; q = plan.extra_compare(c, dict(extra=e ** 2, plan=e, hold=c))
        self.assertEqual([r['year'] for r in q], [2018, 2023]); g = c.iloc[-1] / c['2017-12-31']; self.assertEqual(q[0]['plan']['today'], round(1e4 * g)); self.assertEqual(q[0]['extra']['today'], round(1e4 * g * g)); self.assertEqual(q[0]['lines']['plan'][-1], q[0]['plan']['today']); self.assertEqual(len(q[0]['dates']), len(q[0]['lines']['hold']))
        t = plan.extra_trades(pd.Series([100, 110, 121.], ix[:3]), [0, 1], [1, 3], True); self.assertEqual(t[0]['pct'], round(10 - .3 - 12 / 365.25, 1)); self.assertIsNone(t[1]['end'])
    def test_half_sell_money(self):
        i = pd.date_range("2030-01-01", periods=2); c = pd.Series([100., 80.], i); g = plan.trim_factor(c, [dict(i=0, price=100., end=1, why="oversold")]).prod(); self.assertAlmostEqual(g, .5 + .5 * (1 - 2 * validate.COST) * 100 / 80, places=9)
    def test_compass_strategy(self):
        i = pd.date_range("2027-01-01", periods=6); v = pd.DataFrame([(10, 0), (3, 0), (0, 5), (0, 0), (0, 0), (10, 0)], i, ["value", "risk"])
        o, t, now = plan.simulate_compass(pd.Series(1.0, i), v); self.assertEqual([(x["i"], x["side"]) for x in t], [(1, "buy"), (3, "sell")]); self.assertEqual(now, "Buy")
    def test_calendar(self):
        f = lambda s: plan.season(pd.Timestamp(s)); self.assertEqual([f(x) for x in ("2026-12-24", "2027-01-31", "2027-02-01", "2029-09-30", "2029-10-01", "2030-01-01")], ["bottoming", "bottoming", "climbing", "climbing", "topping", "falling"])
        self.assertEqual([plan.next_dates(pd.Timestamp(x))["selling_start"] for x in ("2026-12-24", "2029-12-31", "2030-01-01")], ["2029-10-01", "2029-10-01", "2033-10-01"])
    def test_a_failed_indicator_keeps_its_vote(self):
        keys = [k for _, items in plan.GROUPS for k, *_ in items]; low = {k: 0.5 for k in keys} | dict(dom=60, m2=6, nupl=-1, wma200=-5, puell=.4, ahr999=.3, spx=-30)
        row = lambda d, v, **x: pd.Series({"date_utc": d, "value": v, "risk": 0} | low | x); nan = float("nan"); seen = {}
        self.assertEqual(plan.with_kept(row("2026-12-28", 17), seen), (17, 0))
        gone = dict(mvrv=nan, nupl=nan, puell=nan, dom=nan)
        self.assertEqual(plan.with_kept(row("2026-12-29", 13, **gone), seen), (17, 0))                       # last votes kept
        self.assertEqual(plan.with_kept(row("2027-01-11", 13, **gone), seen), (17, 0))                       # still, after 14 days
        self.assertEqual(plan.with_kept(row("2027-01-12", 13, **gone), seen), (13, 0))                       # then they count as unknown
        self.assertEqual(plan.with_kept(row("2027-01-13", 16, mvrv=3.0) , seen), (16, 0))                    # a real figure is never overruled
        self.assertEqual(plan.with_kept(row("2027-01-14", 16, mvrv=nan), seen), (16, 1))                     # a sell vote is kept too
        self.assertEqual(plan.with_kept(pd.Series({"date_utc": "2027-01-15", "value": 4, "risk": 2}), {}), (4, 2))

    def test_compass_votes_match_its_total(self):
        r = dict(mvrv=.950549, nupl=-.052, puell=.5976, mayer=.72, wma200=-28.3, ma2y=.5677, ahr999=.188, rsi_d=47.7, rsi_w=31.4, pi=.4929, dom=54.5, alt=42.5, cbbi=19.24, spx=-37.6, fng=15, m2=5.87, dxy=1.0229)
        v = [x["vote"] for g in plan.indicators(r) for x in g["items"]]; self.assertEqual((v.count("cheap"), v.count("neutral"), v.count("risky")), (12, 5, 0))

class Summary(unittest.TestCase):
    def test_money_checks_read_the_right_way(self):
        i = pd.date_range("2025-01-01", "2026-12-26"); up = pd.Series(np.linspace(100, 130, len(i)), i); flat = pd.Series(1.0, i)
        m = dict(dollar=up, fed_assets=6000 - up, tga=flat, rrp=flat, ecb=flat, boj=flat, eurusd=flat, usdjpy=flat); k = brief.money_checks(m); self.assertFalse(k["dollar"][0].iloc[-1]); self.assertFalse(k["global"][0].iloc[-1])
        m.update(dollar=-up + 300, fed_assets=6000 + up); k = brief.money_checks(m); self.assertTrue(k["dollar"][0].iloc[-1]); self.assertTrue(k["global"][0].iloc[-1])
        self.assertAlmostEqual(brief.global_money(dict(fed_assets=flat * 6750, tga=flat * 850, rrp=flat, ecb=flat * 5906, boj=flat * 627463, eurusd=flat * 1.0693, usdjpy=flat * 161.67)).iloc[-1], 6750 - 850 - 1 + 5906 * 1.0693 + 627463 / 161.67, places=6)
    def test_two_closes_in_a_row_and_the_price_line(self):
        self.assertEqual([brief.run_of(x) for x in ([1, 0, 1, 1], [1, 0], [])], [2, 0, 0]); self.assertAlmostEqual(brief.model_low("2026-10-30") / 72143, 1, places=3)
        i = pd.date_range("2026-12-01", "2026-12-26"); self.assertEqual(str(brief.weeks(pd.Series(1.0, i)).index[-1].date()), "2026-12-20")
    def test_the_page_names_no_analyst(self):
        d = validate.load(); pl = json.load(open(f"{ROOT}/data/plan.json")); b = brief.build(d.close.loc[:"2026-12-26"], {}, pl, pd.Timestamp("2026-12-27")); self.assertNotIn("cowen", b)
        for x in (json.dumps(b), open(f"{ROOT}/index.html", encoding="utf-8").read()): self.assertNotRegex(x.lower(), "cowen|benjamin")

class LiveTest(unittest.TestCase):
    """The paper accounts: every kind of order, and every way the data can go wrong."""
    F, G = .001, .0005                                      # spot and futures fee
    def Q(s, p=100.0): return {"Binance": (p, p), "OKX": (p, p), "Bitget": (p, p), "OKX futures": (p, p)}
    def pl(s, day="2027-01-01", own=True, half=False, short=False, extra=False, price=100.0, votes=None, safe=None, main=0.0):
        return dict(as_of=day, price=price, stage="hold", compass=dict(as_of=votes or day), position=dict(owns=own), trim=dict(now={} if not half else dict(x=1), signal=None), short=dict(now=dict(x=1) if short else None, signal=None), extra=dict(on=extra, next=None), safety=safe or dict(own=own, half=half, short=short), main=dict(as_of=day, size=main, ready=True, note=None))
    def now(s, day, h=0): return pd.Timestamp(day) + pd.Timedelta(days=1, hours=h, minutes=30)
    def go(s, st, p=100.0, h=0, q=None, rates=lambda a, b: (0.0, str(b)), **k):
        d = k.get("day", "2027-01-01"); return trader.step(st, s.pl(price=p, **k), s.Q(p) if q is None else q, s.now(d, h), rates)
    def test_a_whole_cycle_adds_up(self):
        f, g = self.F, self.G; st, o, _ = self.go(None); a = st["accounts"]["plan"]; b = 100 / (1 + f); self.assertAlmostEqual(a["btc"], b); self.assertAlmostEqual(a["cash"], 0)
        st, o, _ = self.go(st, 200, day="2027-01-02", half=True); a = st["accounts"]["plan"]; self.assertAlmostEqual(a["btc"], b / 2); self.assertAlmostEqual(a["cash"], b / 2 * 200 * (1 - f))
        st, o, _ = self.go(st, 160, day="2027-01-03"); a = st["accounts"]["plan"]; b2 = b / 2 + b / 2 * 200 * (1 - f) / 160 / (1 + f); self.assertAlmostEqual(a["btc"], b2); self.assertFalse(a["half"])
        st, o, _ = self.go(st, 300, day="2027-01-04", own=False); a = st["accounts"]["plan"]; c = b2 * 300 * (1 - f); self.assertAlmostEqual(a["cash"], c); self.assertEqual(a["btc"], 0)
        st, o, _ = self.go(st, 300, day="2027-01-05", own=False, short=True); a = st["accounts"]; self.assertAlmostEqual(a["plan"]["cash"], c - c / 4 * g); self.assertIsNone(a["spot"]["short"])
        st, o, _ = self.go(st, 150, day="2027-01-06", rates=lambda x, y: (.001, str(y))); a = st["accounts"]["plan"]; got = .001 * c / 4 / 300 * 150; back = c - c / 4 * g + c / 4 - c / 8 * (1 + g) + got; self.assertAlmostEqual(a["btc"], back / 150 / (1 + f), places=6); self.assertAlmostEqual(st["accounts"]["spot"]["btc"], c / 150 / (1 + f), places=6)
        self.assertEqual([x["order"] for x in o if x["account"] == "plan"], ["Close the short", "Buy"]); self.assertAlmostEqual(st["accounts"]["hold"]["btc"], b)
    def test_the_half_extra_is_opened_and_closed(self):
        st, *_ = self.go(None); st, o, _ = self.go(st, 100, day="2027-01-02", extra=True); l = st["accounts"]["extra"]["loan"]; b = 100 / (1 + self.F); self.assertAlmostEqual(l["btc"], b / 2); self.assertIsNone(st["accounts"]["plan"]["loan"])
        up, o, _ = self.go(st, 120, day="2027-01-03"); self.assertGreater(up["accounts"]["extra"]["btc"], b); dn, o, _ = self.go(st, 80, day="2027-01-03"); a = dn["accounts"]["extra"]; self.assertLess(a["btc"], b); self.assertGreaterEqual(a["cash"], -1e-9); self.assertIsNone(a["loan"])
        x, o, _ = self.go(st, 80, day="2027-01-03", own=False); self.assertEqual(x["accounts"]["extra"]["btc"], 0); self.assertGreater(x["accounts"]["extra"]["cash"], 0)
    def test_orders_use_one_exchange_and_only_a_confirmed_price(self):
        q = {"OKX": (99.9, 100.1), "Binance": (99.8, 100.0), "Bitget": (100.0, 100.2), "OKX futures": (100, 100)}; m = trader.market(q); self.assertEqual((m["buy_on"], m["ask"], m["sell_on"], m["bid"], m["buy_fee"]), ("OKX", 100.1, "OKX", 99.9, .001))
        q["Binance"] = (90, 90.1); self.assertEqual(trader.market(q)["ask"], 100.1)                                                # one wrong witness is ignored
        q["Binance"] = (99.8, 100.0); q["OKX"] = (90, 90.1); self.assertIsNone(trader.market(q))                                    # too good to be true
        self.assertIsNone(trader.market({"Binance": (100, 100), "Bitget": (100, 100)})); self.assertIsNone(trader.market({"OKX": (100, 100), "Binance": (103, 103)})); self.assertIsNone(trader.market({"OKX": (100, 100), "OKX futures": (100, 100)}))
    def test_funding_is_charged_once_and_caught_up(self):
        ms = lambda t: str(int(pd.Timestamp(t).timestamp() * 1000)); rows = [dict(fundingTime=ms(t), realizedRate="0.0001", fundingRate="9") for t in pd.date_range("2026-12-20", "2027-01-05", freq="8h")]
        class R:
            def json(s): return dict(data=rows)
        keep, trader.get = trader.get, lambda u: R()
        try:
            r, to = trader.funding("2027-01-02 00:30:00", pd.Timestamp("2027-01-03 00:30")); self.assertAlmostEqual(r, .0003); self.assertEqual(to, "2027-01-03 00:00:00"); self.assertEqual(trader.funding(to, pd.Timestamp("2027-01-03 05:00")), (0, to))
            with self.assertRaises(RuntimeError): trader.funding("2026-12-01 00:30:00", pd.Timestamp("2027-01-03"))
            st, *_ = self.go(None, rates=trader.funding); st, *_ = self.go(st, day="2027-01-02", extra=True, rates=trader.funding); b = st["accounts"]["extra"]["loan"]["btc"]
            def down(a, b): raise RuntimeError("down")
            st, *_ = self.go(st, h=9, day="2027-01-02", extra=True, rates=down); self.assertEqual(st["accounts"]["extra"]["loan"]["funding"], 0); self.assertEqual(st["problems"], [])
            for h in (17, 18, 19): st, *_ = self.go(st, h=h, day="2027-01-02", extra=True, rates=trader.funding)
            self.assertAlmostEqual(st["accounts"]["extra"]["loan"]["funding"], b * 100 * .0002)
            held, o, _ = self.go(st, day="2027-01-03", rates=down); self.assertEqual((o, held["done"]), ([], "2027-01-02"))        # no closing without knowing the cost
        finally: trader.get = keep
    def test_one_order_a_day_however_often_it_runs(self):
        st, o, row = self.go(None); self.assertEqual(len(o), 5); self.assertTrue(row)
        for h in range(1, 23): st, o, row = self.go(st, 100 + h, h=h); self.assertEqual((o, row), ([], None))
        self.assertEqual((st["days"], st["runs"]), (1, 23))
    def test_bad_data_places_nothing_and_the_next_good_run_catches_up(self):
        st, *_ = self.go(None); sell = dict(day="2027-01-02", own=False, short=True); far = {"Binance": (100, 100), "OKX": (103, 103), "OKX futures": (100, 100)}; nofut = {k: v for k, v in self.Q().items() if k != "OKX futures"}
        bad = [dict(q={}), dict(q={"Binance": (100, 100)}), dict(q=far), dict(q=self.Q(180)), dict(q=nofut), dict(votes="2026-12-30"), dict(h=30)]
        for k in bad: n, o, row = self.go(st, **{**sell, **k}); self.assertEqual((o, row, n["done"]), ([], None, "2027-01-01"), k); self.assertTrue(n["problems"], k); self.assertEqual(n["accounts"], st["accounts"])
        n, o, _ = self.go(n, **sell); self.assertEqual({x["order"] for x in o}, {"Sell everything", "Open the short"}); self.assertEqual(n["accounts"]["hold"]["btc"], st["accounts"]["hold"]["btc"])
        n, o, _ = self.go(st, day="2027-01-02", own=False, q=nofut); self.assertEqual(len(o), 4)                                  # futures are only needed when an order uses them
    def test_days_missed_in_an_outage_are_counted_and_caught_up(self):
        st, *_ = self.go(None); st, o, _ = self.go(st, day="2027-01-06", own=False, short=True); self.assertEqual((st["missed_days"], st["streak"]), (4, 1)); self.assertEqual([x["order"] for x in o if x["account"] == "plan"], ["Sell everything", "Open the short"])
    def test_a_crash_while_saving_repeats_nothing(self):
        t = tempfile.mkdtemp(); os.makedirs(f"{t}/data"); keep, trader.ROOT = trader.ROOT, t
        try:
            trader.run(self.pl(), self.now("2027-01-01"), self.Q()); swap = os.replace
            def broken(a, b): raise OSError("disk")
            os.replace = broken
            try:
                with self.assertRaises(OSError): trader.run(self.pl("2027-01-02", own=False), self.now("2027-01-02"), self.Q())
            finally: os.replace = swap
            self.assertEqual(json.load(open(f"{t}/data/paper.json"))["done"], "2027-01-01"); st = trader.run(self.pl("2027-01-02", own=False), self.now("2027-01-02"), self.Q()); self.assertEqual(sum(x["order"] == "Sell everything" for x in st["trades"]), 4)
            os.remove(f"{t}/data/paper_trades.csv"); trader.run(self.pl("2027-01-02", own=False), self.now("2027-01-02", 1), self.Q()); self.assertEqual(sum(1 for _ in open(f"{t}/data/paper_trades.csv")), 10)
            json.dump(dict(started="x"), open(f"{t}/data/paper.json", "w")); st = trader.run(self.pl(), self.now("2027-01-01"), self.Q()); self.assertEqual((len(st["trades"]), st["runs"]), (5, 1)); self.assertTrue(os.path.exists(f"{t}/data/paper_first_start.json"))
        finally: trader.ROOT = keep; shutil.rmtree(t)
    def test_past_orders_replayed_through_the_account_match_the_plan(self):
        """Every trade the plan ever made, sent through the live code at the same prices and fees, must land on the plan's own curve."""
        c, votes, up, *_ = plan.load(); own, *_ = plan.simulate(c, votes, up); full = validate.load().close; sh, cur, *_ = plan.simulate_short(c, own, full.rolling(plan.SHORT_AVERAGE).mean()); tm, hf, *_ = plan.simulate_trim(c, own, full, plan.heat(full).reindex(c.index).hot)
        sh += [cur] if cur else []; tm += [hf] if hf else []; H, S = np.zeros(len(c), bool), np.zeros(len(c), bool)
        for q in tm: H[q["i"]:q.get("end", len(c))] = True
        for q in sh: S[q["i"]:q.get("end", len(c))] = True
        curve = plan.curve(c, own) * plan.short_factor(c, sh).cumprod() * plan.trim_factor(c, tm).cumprod(); a = trader.new_account(); worst = 0; k = validate.COST
        for i, (t, p) in enumerate(c.items()):
            q = dict(bid=p, ask=p, mid=p, buy_fee=k, sell_fee=k, buy_on="", sell_on="", futures=dict(bid=p, ask=p, fee=k, on="")); trader.follow(a, dict(own=bool(own.iloc[i]), half=H[i], short=S[i], extra=False), q, t); worst = max(worst, abs(trader.value(a, q, t) / 10000 / curve.iloc[i] - 1))
        self.assertLess(worst, .003)

class EarlyExit(unittest.TestCase):
    """The paper test that sells when a top seems to have come early."""
    def test_it_needs_a_year_a_low_price_and_both_money_checks_against(self):
        f = lambda days=400, close=90, dollar=False, money=False, out=False: safety.rule(dict(out=out, days=days), close, 100, dollar, money)
        self.assertEqual(f(), "out"); self.assertIsNone(f(days=365)); self.assertIsNone(f(close=100)); self.assertIsNone(f(dollar=True)); self.assertIsNone(f(money=True)); self.assertIsNone(f(dollar=None)); self.assertIsNone(f(money=None))
        self.assertEqual(f(out=True, dollar=True, money=True), "in"); self.assertIsNone(f(out=True, dollar=True)); self.assertIsNone(f(out=True, dollar=True, money=None))
    def test_it_only_ever_sells_what_the_plan_holds_and_rejoins(self):
        c, votes, up, *_ = plan.load(); own, *_ = plan.simulate(c, votes, up); avg = validate.load().close.rolling(safety.AVERAGE).mean().reindex(c.index).values
        same, did, *_ = safety.replay(c, own, votes, up, lambda i, s: None); self.assertTrue((same.values == (own.values > 0)).all()); self.assertEqual(did, {})
        hold, did, *_ = safety.replay(c, own, votes, up, lambda i, s: safety.rule(s, c.iloc[i], avg[i], False, False)); self.assertFalse((hold.values & ~(own.values > 0)).any()); self.assertIn("out", did.values())
        for i, x in did.items(): self.assertEqual(bool(hold.iloc[i + 1]), x == "in"); self.assertEqual(bool(hold.iloc[i]), x == "out")      # decided at one close, done at the next
        buys = np.where(np.diff(own.values) > 0)[0] + 1; self.assertTrue(all(hold.iloc[i] for i in buys))                                  # every buy of the plan brings it back in
    def test_a_written_day_is_never_changed(self):
        t = tempfile.mkdtemp(); shutil.copytree(f"{collect.ROOT}/data", f"{t}/data"); keep = plan.ROOT, validate.ROOT; plan.ROOT = validate.ROOT = t
        try:
            if os.path.exists(f"{t}/data/safety.json"): os.remove(f"{t}/data/safety.json")
            c, *_ = plan.load(); now = c.index[-1] + pd.Timedelta(days=1, hours=2); i = pd.date_range(end=c.index[-1], periods=400); m = dict(dollar=pd.Series(np.arange(400) + 100.0, i))
            a = safety.build(c, m, now); first = json.load(open(f"{t}/data/safety.json")); self.assertEqual(list(first), [str(c.index[-1].date())]); self.assertIs(a["dollar_helps"], False); self.assertIsNone(a["money_helps"])
            m["dollar"] = m["dollar"][::-1].set_axis(i); b = safety.build(c, m, now); self.assertIs(b["dollar_helps"], True); self.assertEqual(json.load(open(f"{t}/data/safety.json")), first)
            self.assertIsNone(safety.build(c, m, now + pd.Timedelta(days=60))["dollar_helps"])                                                # two-month-old figures are ignored
            os.remove(f"{t}/data/safety.json"); safety.build(c, m, now, final=False); self.assertFalse(os.path.exists(f"{t}/data/safety.json"))
        finally: plan.ROOT, validate.ROOT = keep; shutil.rmtree(t)
    def test_the_account_joins_as_a_copy_then_goes_its_own_way(self):
        L = LiveTest(); st, *_ = L.go(None); del st["accounts"]["safe"]; before = json.dumps(st["accounts"]); st, o, _ = L.go(st, h=1); self.assertEqual(st["accounts"]["safe"], st["accounts"]["plan"]); self.assertEqual(o, []); del st["accounts"]["safe"]; self.assertEqual(json.dumps(st["accounts"]), before)
        st, *_ = L.go(st, h=2); st, o, row = L.go(st, 80, day="2027-01-02", safe=dict(own=False, half=False, short=False)); self.assertEqual([(x["account"], x["order"]) for x in o], [("safe", "Sell everything")])
        n, o, _ = L.go(st, 60, day="2027-01-03"); self.assertEqual([(x["account"], x["order"]) for x in o], [("safe", "Buy")]); self.assertGreater(n["accounts"]["safe"]["btc"], n["accounts"]["plan"]["btc"])

class MainPlan(unittest.TestCase):
    """The main plan: its rule, its weekly money figures, its past results and its live account."""
    @classmethod
    def setUpClass(k):
        k.full = validate.load().close.loc[:"2026-12-27"]; P = json.load(open(f"{ROOT}/data/plan.json")); k.start = P["chart"]["start"]; k.c = k.full.loc[k.start:]; k.letters = P["chart"]["plan"][:len(k.c)]; k.w = swing.weeks()
        k.d = swing.signal(k.c, k.full, k.letters, k.w)
    def test_every_answer_of_the_rule(self):
        f = swing.decide
        for L in "BKWTSDH": self.assertEqual(f(True, 0, 4, L)[0], 0); self.assertEqual(f(False, 1, 4, L)[0], 0); self.assertEqual(f(False, 0, 3, L)[0], 0)        # no help, no long; any help or a missing figure, no short
        self.assertEqual({L: f(True, 1, 4, L)[0] for L in "BKWTSDH"}, dict(B=1, K=1, W=1, T=0, S=1, D=0, H=1)); self.assertEqual({L: f(False, 0, 4, L)[0] for L in "BKWTSDH"}, dict(B=0, K=-1, W=-1, T=-1, S=-1, D=-1, H=-1))
        self.assertEqual(f(True, 1, 1, "K")[0], 1)
    def test_it_waits_for_the_indicators_only_when_they_matter(self):
        f = swing.needs_votes; self.assertFalse(f(True, 0, 4)); self.assertFalse(f(False, 1, 4)); self.assertFalse(f(False, 0, 3)); self.assertTrue(f(True, 1, 4)); self.assertTrue(f(False, 0, 4))
        P = json.load(open(f"{ROOT}/data/plan.json")); t = tempfile.mkdtemp(); shutil.copytree(f"{ROOT}/data", f"{t}/data"); keep = swing.ROOT; swing.ROOT = t
        try:
            for day, need in (("2026-12-20", True), ("2026-07-01", False), ("2026-11-10", True), ("2024-03-05", True)):
                n = (pd.Timestamp(day) - pd.Timestamp(self.start)).days + 1; q = {**P, "as_of": day, "compass": {**P["compass"], "as_of": str((pd.Timestamp(day) - pd.Timedelta(days=1)).date())}, "chart": {**P["chart"], "plan": P["chart"]["plan"][:n]}}
                now = pd.Timestamp(day) + pd.Timedelta(days=1); self.assertEqual(swing.build({}, q, now + pd.Timedelta(minutes=4))["ready"], not need, day); self.assertTrue(swing.build({}, q, now + pd.Timedelta(hours=12))["ready"])
        finally: swing.ROOT = keep; shutil.rmtree(t)
    def test_no_day_uses_the_future(self):
        """Cutting the data off at any day must give the same answer for that day."""
        for t in ("2014-03-10", "2018-06-20", "2020-03-15", "2021-01-08", "2022-06-14", "2024-03-05", "2025-10-20", "2026-11-12"):
            i = self.c.index.get_loc(t) + 1; q = swing.signal(self.c.iloc[:i], self.full.loc[:t], self.letters[:i], self.w.loc[:t]).iloc[-1]; o = self.d.loc[t]; self.assertEqual((q.side, q["size"]), (o.side, o["size"]), t)
    def test_sizes_stay_inside_their_limits(self):
        s = self.d["size"].abs(); s = s[s > 0]; self.assertGreaterEqual(s.min(), swing.MIN_SIZE); self.assertLessEqual(s.max(), swing.MAX_SIZE); self.assertTrue((np.sign(self.d["size"]) == self.d.side).all())
    def inputs(self, week, move=0.0):
        """Money figures for each series up to a Sunday, on the days they are really published for."""
        i = pd.date_range(week - pd.Timedelta(days=400), week); r = pd.Series(np.linspace(0, 1, len(i)), i); W = lambda s, k: s[s.index.dayofweek == k]
        return dict(dollar=100 + r * move, conditions=W(1 + r * move, 4), us2y=3 + r * move, fed_assets=W(7000 - r * move, 2), tga=W(800 + 0 * r, 2), rrp=5 + 0 * r, ecb=W(6000 + 0 * r, 4), boj=(700000 + 0 * r)[r.index.day == 1], eurusd=1.1 + 0 * r, usdjpy=150 + 0 * r)
    def test_money_uses_only_figures_already_published(self):
        w = pd.Timestamp("2026-12-20"); m = self.inputs(w, 1.0); a = swing.read_week(m, w); self.assertEqual([a[k][2] for k in swing.CHECKS], [False] * 4); self.assertEqual([swing.read_week(self.inputs(w, -1.0), w)[k][2] for k in swing.CHECKS], [True] * 4)
        late = {k: s.where(s.index <= w - pd.Timedelta(days=swing.LAG[k]), 1e6) for k, s in m.items()}; self.assertEqual(swing.read_week(late, w), a)          # figures not out yet change nothing
        for k in swing.LAG:
            q = {x: s for x, s in m.items() if x != k}; r = swing.read_week(q, w); self.assertEqual([x for x in swing.CHECKS if r[x][2] is None], [dict(dollar="dollar", conditions="conditions", us2y="two_year").get(k, "global_money")])
            q = {**m, k: m[k][m[k].index < w - pd.Timedelta(days=swing.OLD[k] + 5)]}; self.assertIn(None, [v[2] for v in swing.read_week(q, w).values()], k)      # far too old counts as missing
    def test_a_week_is_written_once_and_a_missing_figure_never_trades(self):
        t = tempfile.mkdtemp(); p = f"{t}/w.csv"; w = pd.Timestamp("2026-12-27"); nxt = w + pd.Timedelta(days=7); L = open(swing.path("history/money_weeks.csv")).read().splitlines(); open(p, "w").write("\n".join(x for x in L if x[:4] == "week" or x[:10] <= "2026-12-27") + "\n")
        try:
            before = open(p).read(); m = self.inputs(nxt, 1.0); sat = nxt - pd.Timedelta(days=1); h = lambda n: nxt + pd.Timedelta(days=1, hours=n)
            self.assertIsNone(swing.update_weeks(m, sat, h(-20), p)); self.assertEqual(open(p).read(), before)                       # the week is not over
            part = {k: v for k, v in m.items() if k != "us2y"}; self.assertIn("waiting", swing.update_weeks(part, nxt, h(1), p)); self.assertEqual(open(p).read(), before)
            self.assertIn("without: two_year", swing.update_weeks(part, nxt, h(12), p)); q = swing.weeks(p).iloc[-1]; self.assertTrue(pd.isna(q.two_year)); self.assertEqual(q.dollar, 0)
            done = open(p).read(); swing.update_weeks(self.inputs(nxt, -1.0), nxt, h(13), p); self.assertEqual(open(p).read(), done)
            help_, known_ = swing.daily(swing.weeks(p), pd.DatetimeIndex([nxt])); self.assertEqual(swing.decide(False, help_.iloc[0], known_.iloc[0], "K")[0], 0)
        finally: shutil.rmtree(t)
    def test_saved_copies_cover_an_outage(self):
        t = tempfile.mkdtemp(); os.makedirs(f"{t}/data"); keep, swing.ROOT = swing.ROOT, t
        try:
            w = pd.Timestamp("2026-12-20"); m = self.inputs(w, 1.0); a = swing.read_week(swing.remember(m), w); self.assertEqual(swing.read_week(swing.remember({}), w), a)
            m["dollar"] = m["dollar"].iloc[-3:] + 5; o = swing.remember(m)["dollar"]; self.assertGreater(len(o), 300); self.assertGreater(o.iloc[-1], 105); self.assertLess(o.iloc[-4], 102)          # a newer figure replaces the old one, the rest stays
        finally: swing.ROOT = keep; shutil.rmtree(t)
    def test_an_account_by_hand(self):
        i = pd.date_range("2027-01-01", periods=4); f, g = swing.SPOT_FEE + swing.SLIP, swing.FUTURES_FEE + swing.SLIP; p = pd.Series([100., 110, 99, 99], i)
        v = swing.account(p, [.5, .5, 0, 0]); n = .5 / 100; cash = 1 - .5 * f - .5; self.assertAlmostEqual(v.iloc[1], cash + n * 110); self.assertAlmostEqual(v.iloc[3], cash + n * 99 * (1 - f))
        v = swing.account(p, [-1., -1, 0, 0]); q = 1 - g - .01 * 10 - .01 * 100 * swing.SHORT_COST / 365.25; self.assertAlmostEqual(v.iloc[1], q); self.assertAlmostEqual(v.iloc[2], q + .01 * 11 - .01 * 110 * swing.SHORT_COST / 365.25 - .01 * 99 * g)
        self.assertEqual(swing.split(1.6)[0], 1.0); self.assertAlmostEqual(swing.split(1.6)[1], .6); self.assertEqual(swing.split(-.7), (0.0, -.7)); self.assertEqual(swing.split(.4), (.4, 0.0))
    def test_the_live_account_lands_on_the_past_curve(self):
        """Every past order of the main plan, sent through the live code at the same prices, fees and costs."""
        d = self.d.loc["2019-01-01":]; k, g = swing.SPOT_FEE + swing.SLIP, swing.FUTURES_FEE + swing.SLIP; curve = swing.account(d.close, d["size"]); a = trader.new_main(); worst = 0; last = None
        for t, p, z in zip(d.index, d.close, d["size"]):
            if a["fut"] and last: a["fut"]["funding"] += abs(a["fut"]["btc"]) * last * (swing.LONG_COST if a["fut"]["btc"] > 0 else swing.SHORT_COST) / 365.25
            q = dict(bid=p, ask=p, mid=p, buy_fee=k, sell_fee=k, buy_on="", sell_on="", futures=dict(bid=p, ask=p, fee=g, on="")); trader.follow_main(a, float(z), q, t); self.assertEqual(trader.follow_main(a, float(z), q, t), []); worst = max(worst, abs(trader.value(a, q, t) / 10000 / curve[t] - 1)); last = p
        self.assertLess(worst, .01)
    def test_the_live_account_long_short_and_funding(self):
        L = LiveTest(); st, *_ = L.go(None); self.assertEqual(st["accounts"]["main"]["cash"], 10000.0); names = lambda o: [x["order"] for x in o if x["account"] == "main"]
        st, o, row = L.go(st, 100, day="2027-01-02", main=1.5); a = st["accounts"]["main"]; self.assertEqual(names(o), ["Buy with futures", "Buy"]); self.assertAlmostEqual(a["fut"]["btc"], 50); self.assertGreaterEqual(a["cash"], -1e-9); self.assertEqual(row["main_size"], 1.5)
        st, o, _ = L.go(st, 110, day="2027-01-03", main=-.5, rates=lambda x, y: (.001, str(y))); a = st["accounts"]["main"]; self.assertEqual(names(o), ["Close the futures long", "Sell everything"]); self.assertLess(a["fut"]["btc"], 0); self.assertEqual(a["btc"], 0.0)
        v = trader.value(a, trader.market(L.Q(110)), L.now("2027-01-03")); self.assertAlmostEqual(v, 10000 + 1000 + 500 - 5.5 - (10000 / 1.001 * .001) - 5000 * .0005, delta=25)
        st, o, _ = L.go(st, 100, day="2027-01-04", main=0.0, rates=lambda x, y: (.001, str(y))); a = st["accounts"]["main"]; self.assertEqual(names(o), ["Close the short"]); self.assertIsNone(a["fut"]); self.assertGreater(a["cash"], v + 400)             # a short earns when the price falls
    def test_the_second_account_never_goes_above_all_the_money(self):
        L = LiveTest(); st, *_ = L.go(None); st, o, _ = L.go(st, 100, day="2027-01-02", main=1.6); a = st["accounts"]["calm"]; self.assertEqual([x["order"] for x in o if x["account"] == "calm"], ["Buy"]); self.assertIsNone(a["fut"]); self.assertEqual(a["size"], 1.0); self.assertGreaterEqual(a["cash"], -1e-9)
        st, o, _ = L.go(st, 100, day="2027-01-03", main=1.2); self.assertEqual([x["order"] for x in o if x["account"] == "calm"], []); self.assertTrue([x for x in o if x["account"] == "main"])
        st, o, _ = L.go(st, 100, day="2027-01-04", main=-1.8); self.assertAlmostEqual(st["accounts"]["calm"]["fut"]["btc"] * 100 / trader.value(st["accounts"]["calm"], trader.market(L.Q()), L.now("2027-01-04")), -1, places=2)
    def test_the_bounce_buy(self):
        b, T, *_ = swing.bounce(self.d, self.full); s = self.d["size"]; self.assertTrue((b[s != 0] == s[s != 0]).all()); x = b[(s == 0) & (b != 0)]; self.assertTrue((x > 0).all() and (x <= 1).all())      # it never touches the main plan's own trades
        for i, j, w in T: self.assertLess(self.d.close.iloc[i] / self.d.average.iloc[i], .95); self.assertGreater(self.d.close.iloc[i], self.full.loc[:self.d.index[i]].iloc[-10:].mean())
        for t in ("2019-10-10", "2022-02-01", "2022-07-05", "2026-12-15"): self.assertEqual(swing.bounce(self.d.loc[:t], self.full.loc[:t])[0].iloc[-1], b[t], t)                                        # no day uses the future
        L = LiveTest(); st, *_ = L.go(None); p = L.pl("2027-01-02"); p["main"]["bounce"] = dict(size=.5); st, o, _ = trader.step(st, p, L.Q(), L.now("2027-01-02"), lambda a, b: (0.0, str(b))); self.assertEqual([(x["account"], x["order"]) for x in o], [("bounce", "Buy")])
    def test_the_tuned_plan(self):
        d = self.d; s = d["size"]; b = swing.bounce(d, self.full)[0]
        for times in (1.0, 1.5):
            t = swing.tuned(d, self.full, times); self.assertTrue((np.sign(t[s != 0]) == np.sign(s[s != 0])).all()); self.assertTrue((t[s == 0] == b[s == 0]).all()); self.assertLessEqual(t.abs().max(), swing.MAX_SIZE)
            stay = (s > 0) & (s.shift() > 0); self.assertTrue((t[stay] <= t.shift()[stay] + 1e-12).all())                       # a long is never added to
            for day in ("2020-11-20", "2022-05-10", "2024-03-05", "2026-11-12", "2026-12-20"): self.assertEqual(swing.tuned(d.loc[:day], self.full.loc[:day], times).iloc[-1], t[day], day)      # no day uses the future
        self.assertTrue((swing.tuned(d, self.full, 1.5).abs() >= swing.tuned(d, self.full).abs() - 1e-12).all())
    def test_the_bigger_sizes(self):
        d = self.d.loc[swing.START:]; s = d["size"]; o = swing.sizes_page(d); one = swing.trades(d, swing.account(d.close, s))
        self.assertEqual([r["times"] for r in o["rows"]], [1, 1.5, 2, 3])
        for r in o["rows"]:
            self.assertFalse(r["gone"]); self.assertGreater(r["left"], 0)
            if r["times"] == 1: continue
            b = swing.bigger(d, r["times"], r["most"]); self.assertTrue((np.sign(b) == np.sign(s)).all()); self.assertLessEqual(b.abs().max(), r["most"]); self.assertEqual(len(r["trades"]), len(one)); self.assertEqual(len(r["size"]), len(d))      # same entries and exits
            stay = (s > 0) & (s.shift() > 0); self.assertTrue((b[stay] <= b.shift()[stay] + 1e-12).all())
            for day in ("2020-11-20", "2022-05-10", "2024-03-05", "2026-11-12"): self.assertEqual(swing.bigger(d.loc[:day], r["times"], r["most"]).iloc[-1], b[day], day)
        self.assertTrue(all(a["growth"] < b["growth"] for a, b in zip(o["rows"], o["rows"][1:])))
    def test_a_cut_of_a_long_is_never_a_purchase(self):
        """Follows the coins themselves: while a long is open there may only be fewer of them, whatever the price did."""
        d = self.d.loc[swing.START:]; p = d.close.values
        for times, most in ((1.5, 2.0), (2, 4.0), (3, 4.0)):
            z = swing.bigger(d, times, most).values; cash, q, k, sold = 1.0, 0.0, 0.0, 0
            for i in range(len(z)):
                if i: cash += q * (p[i] - p[i - 1]) - abs(q) * p[i - 1] * (swing.LONG_COST if q > 0 else swing.SHORT_COST) / 365.25
                if z[i] != k:
                    n = z[i] * cash / p[i]
                    if q > 0 and n > 0: self.assertLess(n, q * 1.002, d.index[i]); sold += 1
                    q, k = n, z[i]
            self.assertGreater(sold, 5)
            z, real = swing.bigger(d, times, most, True); e = swing.account(d.close, z, 0, 0); held = z.iloc[0] / p[0]
            for i in range(1, len(z)):
                if z.iloc[i]:
                    held = z.iloc[i] / p[i] * e.iloc[i] if z.iloc[i] != z.iloc[i - 1] else held; self.assertAlmostEqual(real.iloc[i], held * p[i] / e.iloc[i], delta=.03 + .02 * abs(z.iloc[i]), msg=d.index[i])      # what the trade really is, from the coins
        row = swing.sizes_page(d.loc[:"2024-01-08"])["rows"][3]; self.assertEqual(row["now"], 4.0); self.assertAlmostEqual(row["real"], 1.85, delta=.05)
        z = swing.bigger(d, 3, 4.0); self.assertEqual(z["2017-01-03"], z["2017-01-04"]); self.assertLess(z["2017-01-07"], z["2017-01-04"])      # 4 January 2017: the old rule bought here, a day before a 21% fall

    def test_a_funding_outage_cannot_trap_a_trade(self):
        L = LiveTest(); st, *_ = L.go(None); st, *_ = L.go(st, day="2027-01-02", main=-1.0); self.assertLess(st["accounts"]["main"]["fut"]["btc"], 0)
        def down(a, b): raise RuntimeError("down")
        n, o, _ = L.go(st, day="2027-01-03", main=0.0, rates=down, h=5); self.assertEqual(o, []); self.assertTrue(n["main_waiting"])
        n, o, _ = L.go(n, day="2027-01-03", main=0.0, rates=down, h=6); self.assertEqual({x["order"] for x in o}, {"Close the short"}); self.assertIsNone(n["accounts"]["main"]["fut"]); self.assertEqual(n["funding_estimated"], 1); self.assertLess(n["accounts"]["main"]["cash"], 10000 - 10)
    def test_the_next_trade_numbers(self):
        sys.path.insert(0, f"{ROOT}/tools"); import next_trade as N; o = N.main(); json.dumps(o); m = json.load(open(f"{ROOT}/data/main.json"))
        self.assertEqual(o["today"]["average"], round(m["average"])); self.assertEqual(o["as_of"], m["as_of"]); self.assertEqual([a["first_after_days"] for a in o["after_the_last_three_lows"]], [31, 22, 44]); self.assertEqual([a["lasting_after_days"] for a in o["after_the_last_three_lows"]], [40, 64, 44])
        self.assertEqual(N.path([100.0] * 49 + [90.0], .01)["days_until_it_crosses"], 10); self.assertIsNone(N.path([100.0] * 49 + [90.0], -.01)["days_until_it_crosses"])
    def test_every_trade_has_a_reason_to_end(self):
        d = self.d.loc[swing.START:]; T = swing.trades(d, swing.account(d.close, d["size"])); self.assertEqual({x["why_exit"] for x in T if x["end"]}, {"average", "money", "cycle"}); self.assertEqual([x["why_exit"] for x in T if x["start"] >= "2026"], ["average", "average", "money", "cycle"])
    def test_the_live_account_waits_when_it_should(self):
        L = LiveTest(); st, *_ = L.go(None)
        def go(**k):
            p = L.pl("2027-01-02", main=-1.0); q = k.pop("q", L.Q()); r = k.pop("rates", lambda a, b: (0.0, str(b))); p["main"] = None if k.get("gone") else {**p["main"], **k}; return trader.step(st, p, q, L.now("2027-01-02"), r)
        for k in (dict(gone=1), dict(ready=False, note="waiting for this week's figures: dollar"), dict(as_of="2027-01-01"), dict(q={x: y for x, y in L.Q().items() if x != "OKX futures"}), dict(q={})):
            n, o, _ = go(**k); self.assertEqual([x for x in o if x["account"] == "main"], []); self.assertTrue(n["main_waiting"], k); self.assertEqual(n["main_done"], "2027-01-01")
        n, o, _ = go(); self.assertEqual([x["order"] for x in o if x["account"] == "main"], ["Open a short"]); self.assertIsNone(n["main_waiting"]); m, o, _ = trader.step(n, L.pl("2027-01-02", main=-1.0), L.Q(), L.now("2027-01-02", 3), lambda a, b: (0.0, str(b))); self.assertEqual(o, [])
    def test_the_page_data_adds_up(self):
        t = tempfile.mkdtemp(); shutil.copytree(f"{ROOT}/data", f"{t}/data"); keep = swing.ROOT; swing.ROOT = t
        try:
            if os.path.exists(f"{t}/data/main_log.csv"): os.remove(f"{t}/data/main_log.csv")
            P = json.load(open(f"{ROOT}/data/plan.json")); o = swing.build({}, P, pd.Timestamp(P["as_of"]) + pd.Timedelta(days=1, hours=1)); e = 1.0
            for x in o["trades"]: e *= 1 + x["pot_pct"] / 100
            full = validate.load().close; d = swing.signal(full.loc[self.start:P["as_of"]], full, P["chart"]["plan"], swing.weeks()).loc[swing.START:]; self.assertAlmostEqual(e / swing.account(d.close, d["size"]).iloc[-1], 1, delta=.03)      # the trades multiply up to the curve
            self.assertEqual(len(o["chart"]["side"]), len(d)); self.assertEqual({x["side"] for x in o["trades"]}, {1, -1}); self.assertTrue(swing.log(o)); self.assertFalse(swing.log(o))
            for day in ("2026-11-10", "2024-03-05", P["as_of"]):                                                              # short, long and cash must all make a file a browser can read
                n = (pd.Timestamp(day) - pd.Timestamp(self.start)).days + 1; q = {**P, "as_of": day, "compass": {**P["compass"], "as_of": day}, "chart": {**P["chart"], "plan": P["chart"]["plan"][:n]}}
                m = swing.build({}, q, pd.Timestamp(day) + pd.Timedelta(days=1, hours=2)); json.dumps(m, allow_nan=False, default=lambda x: x.item()); self.assertEqual(m["side"], {"2026-11-10": -1, "2024-03-05": 1}.get(day, m["side"]))
            r = next(x for x in o["results"] if x["year"] == 2019)["main"]; self.assertGreater(r["per_year_pct"], 60); self.assertLess(r["worst_fall_pct"], 40)
        finally: swing.ROOT = keep; shutil.rmtree(t)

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
        for f in ("data/latest.json", "data/observations.csv", "data/alerts.json", "data/plan.json", "data/plan_log.csv", "data/brief.json", "data/paper.json", "data/paper_log.csv", "data/paper_trades.csv", "data/safety.json", "data/main.json", "data/main_log.csv", "data/money_inputs.json"):
            if os.path.exists(f"{self.r}/{f}"): os.remove(f"{self.r}/{f}")
        import run; self.run_mod = run; self.keep = (run.R, collect.ROOT, validate.ROOT, collect.get, collect.time.sleep); self.pk = (plan.ROOT, plan.get)
        run.R = collect.ROOT = validate.ROOT = plan.ROOT = brief.ROOT = trader.ROOT = swing.ROOT = self.r; collect.time.sleep = lambda s: None
        h = f"{self.r}/data/history/btc_daily.csv"; d = pd.read_csv(h, dtype={"date": str}); d = d[d.date <= "2026-12-24"]; d.to_csv(h, index=False)
        q = f"{self.r}/data/history/compass.csv"; k = pd.read_csv(q, dtype={"date": str}); k[k.date <= "2026-12-24"].to_csv(q, index=False)
        q = f"{self.r}/data/history/money_weeks.csv"; k = open(q).read().splitlines(); open(q, "w").write("\n".join(x for x in k if x[:4] == "week" or x[:10] <= "2026-12-13") + "\n")
        d = d.reset_index(drop=True); self.last = pd.Timestamp(d.date.iloc[-1]); self.px = float(d.close.iloc[-1]); self.mv = d
    def tearDown(self):
        r = self.run_mod; r.R, collect.ROOT, validate.ROOT, collect.get, collect.time.sleep = self.keep; plan.ROOT, plan.get = self.pk; brief.ROOT = trader.ROOT = swing.ROOT = self.pk[0]; trader.get = plan.get; shutil.rmtree(self.t)
    votes = (12, 0)
    def fake(self, now, price, mvrv, down=()):
        days = pd.date_range(end=now.normalize() - pd.Timedelta(days=1), periods=900); ms = lambda t: int(t.timestamp() * 1000)
        class Rp:
            def __init__(s, text="", j=None): s.text = text; s.content = text.encode(); s._j = j
            def json(s): return s._j
        def get(url, tries=3):
            if any(x in url for x in down): raise RuntimeError("HTTP 451")
            if "bookTicker" in url: return Rp(j=dict(bidPrice=str(price - 1), askPrice=str(price + 1)))
            if "bitget" in url: return Rp(j=dict(data=[dict(bidPr=str(price - 2), askPr=str(price + 2))]))
            if "market/ticker" in url: return Rp(j=dict(data=[dict(bidPx=str(price - 3), askPx=str(price + 3))]))
            if "binance.vision" in url: return Rp(j=[[ms(t), "0", "0", "0", str(price), "0", ms(t) + 6 * 86400000, "9e9"] for t in (days[-560::7] if "interval=1w" in url else pd.date_range(self.last + pd.Timedelta(days=1), now.normalize()))])
            if "btccompass" in url: return Rp("date_utc,btc_price,signal,value,neutral,risk\n" + "\n".join(f"{t.date()},1,x,{self.votes[0]},0,{self.votes[1]}" for t in pd.date_range("2026-12-26", now.normalize())))
            if "coinbase" in url: return Rp(j=[[int(t.timestamp()), 0, 0, 0, price] for t in days[-5:]])
            if "fredgraph" in url:
                sid = url.split("id=")[1]; return Rp(f"observation_date,{sid}\n" + "\n".join(f"{t.date()},{'.' if i % 50 == 7 else 100 + np.sin(i / 9)}" for i, t in enumerate(days)))
            if "explore21" in url:
                n, col, v = next(x for x in (("mvrv-ratio", "mvrv_ratio", mvrv), ("z-score", "mvrv_z_score", 0), ("realized-price", "realized_price_usd", price / mvrv), ("puell", "puell_multiple", .5), ("bitcoin-price", "btc_close_usd", price)) if x[0] in url)
                return Rp(f"date,{col}\n" + "\n".join(f"{t.date()},{v}" for t in days))
            if "fng" in url: return Rp(j=dict(data=[dict(timestamp=str(int(t.timestamp())), value="15") for t in days]))
            if "funding-rate-history" in url: return Rp(j=dict(data=[dict(fundingTime=str(ms(t)), fundingRate="-0.0001", realizedRate="-0.0001") for t in days[-90:]]))
            if "open-interest" in url: return Rp(j=dict(data=[dict(ts=str(ms(now)), oiCcy="30000")]))
            if "deribit" in url: return Rp(j=dict(result=dict(data=[[ms(t), 1, 1, 1, 55] for t in days])))
            if "stablecoincharts" in url: return Rp(j=[dict(date=str(int(t.timestamp())), totalCirculatingUSD=dict(peggedUSD=3e11)) for t in days])
            return Rp("<rss><channel><item><title>T</title><link>L</link></item></channel></rss>")
        collect.get = plan.get = trader.get = get
    def test_all_sources_then_change_then_outage(self):
        t = self.last + pd.Timedelta(days=2, minutes=23); self.fake(t, self.px, .99); a = self.run_mod.main(now=t)
        self.assertTrue(all(v.startswith("ok") for v in a["sources"].values()), a["sources"]); self.assertEqual(a["changes"], []); self.assertEqual(a["thesis"]["missing"], [])
        self.assertEqual(a["observations"]["btc"]["as_of"], str((t.normalize() - pd.Timedelta(days=1)).date()))
        self.assertEqual(json.load(open(f"{self.r}/data/plan.json"))["stage"], "buy_zone"); b = json.load(open(f"{self.r}/data/brief.json")); self.assertEqual((b["phase"], b["missing"], b["changed"]), ("bottom", [], [])); self.assertIn(b["money"], range(5)); self.assertIn("2026-12-20", open(f"{self.r}/data/history/money_weeks.csv").read()); self.assertIn("The main plan says: Stay in cash. The cycle plan says: Buy.", b["where"][2])
        w = json.load(open(f"{self.r}/data/paper.json")); self.assertEqual([(o["account"], o["order"]) for o in w["trades"]], [("spot", "Buy"), ("plan", "Buy"), ("extra", "Buy"), ("hold", "Buy"), ("safe", "Buy"), ("bounce", "Buy"), ("tuned", "Buy"), ("tuned15", "Buy")]); self.assertEqual(w["problems"], []); self.assertEqual(w["days"], 1); self.assertEqual((w["main_done"], w["main_waiting"], w["values"]["main"]), (w["done"], None, 10000.0)); self.assertEqual(len(json.load(open(f"{self.r}/data/money_inputs.json"))), 10); self.assertEqual(sum(1 for _ in open(f"{self.r}/data/main_log.csv")), 2)
        self.votes = (3, 0); t2 = t + pd.Timedelta(days=1); self.fake(t2, self.px * 1.6, 1.5); h = self.run_mod.pd; b = self.run_mod.main(now=t2)
        text = " ".join(c["text"] for c in b["changes"]); self.assertIn("MVRV crossed above 1", text); self.assertIn("closed above its 200-day", text); self.assertIn("thesis changed", text)
        b = json.load(open(f"{self.r}/data/brief.json")); self.assertIn("3 indicators say cheap, against 12 the day before.", b["changed"]); again = self.run_mod.main(now=t2 + pd.Timedelta(hours=1)); self.assertIn("3 indicators say cheap, against 12 the day before.", json.load(open(f"{self.r}/data/brief.json"))["changed"]); self.assertNotIn("summary", again["sources"])
        self.assertTrue(any(f.endswith("-change.md") and str(t2.date()) in f for f in os.listdir(f"{self.r}/drafts")))
        self.assertIn("The cycle plan moved to a new stage", text)
        t3 = t2 + pd.Timedelta(days=1); self.fake(t3, self.px * 1.6, 1.5, down=("binance", "fred", "okx", "alternative")); c = self.run_mod.main(now=t3)
        self.assertIn("coinbase", c["sources"]["btc"]); self.assertIn("Macro and liquidity", c["thesis"]["missing"]); self.assertTrue(any(x["level"] == "data" for x in c["changes"]))
        o = json.load(open(f"{self.r}/data/brief.json")); self.assertIsNotNone(o["money"]); self.assertNotIn("the dollar", o["missing"])
        n = sum(1 for _ in open(f"{self.r}/data/observations.csv")); self.run_mod.main(now=t3); self.assertEqual(n, sum(1 for _ in open(f"{self.r}/data/observations.csv")))
    def test_no_price_anywhere(self):
        t = self.last + pd.Timedelta(days=6); self.fake(t, self.px, .99, down=("binance", "coinbase", "bitcoin-price"))
        with self.assertRaises(SystemExit): self.run_mod.main(now=t)
        o = json.load(open(f"{self.r}/data/latest.json")); self.assertEqual(o["thesis"]["confidence"], "Low"); self.assertEqual(o["observations"]["btc"]["quality"], "stale")

if __name__ == "__main__": unittest.main()

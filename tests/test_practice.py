import json, os, shutil, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import practice as P

def made_up(price, funding=()):
    class M(P.B.Pretend):
        def contract(s): return dict(size=.0001, least=1.0, step=1.0, tick=.1, api=True)
        def quote(s): return price[0] - .05, price[0] + .05
        def funding(s, after): return [f for f in funding if f[0] > after]
    return "MEXC", M

class Practice(unittest.TestCase):
    def setUp(s): s.keep = P.ROOT; P.ROOT = tempfile.mkdtemp(); os.makedirs(f"{P.ROOT}/data"); s.px = [50000.0]; s.now = datetime(2027, 1, 5, 1, tzinfo=timezone.utc)
    def tearDown(s): shutil.rmtree(P.ROOT); P.ROOT = s.keep
    def go(s, size, hours=24, **k):
        page = {**dict(as_of=(s.now - timedelta(days=1)).strftime("%Y-%m-%d"), side=(size > 0) - (size < 0), price=s.px[0], ready=True, sizes=dict(rows=[dict(times=3, now=abs(size))])), **k}; o = P.run(s.now, page, made_up(s.px)); s.now += timedelta(hours=hours); return o
    def test_a_whole_trade_in_both_accounts(s):
        o = s.go(0); s.assertTrue(o["drill"]["ok"], o["drill"]); s.assertEqual([a["value"] for a in o["accounts"].values()], [1000, 100])
        o = s.go(1.5, 1); n = len(o["accounts"]["1000"]["orders"]); o = s.go(1.5); s.assertEqual(len(o["accounts"]["1000"]["orders"]), n); s.assertEqual(o["drills"], 2)
        s.px[0] *= 1.1; o = s.go(-2); s.assertAlmostEqual(o["accounts"]["1000"]["value"], 1149 - 4, delta=4); s.assertAlmostEqual(o["accounts"]["100"]["value"] / 10, o["accounts"]["1000"]["value"] / 100, delta=.1)
        s.px[0] *= .9; o = s.go(0); s.assertGreater(o["accounts"]["1000"]["value"], 1350); s.assertEqual(o["accounts"]["1000"]["contracts"], 0); s.assertEqual(len(o["accounts"]["1000"]["log"]), 4); json.dumps(o, allow_nan=False)
    def test_bad_data_trades_nothing(s):
        s.go(0); o = s.go(2, ready=False); s.assertIn("not final", o["accounts"]["100"]["problem"]); s.assertEqual(o["accounts"]["100"]["orders"], []); s.assertEqual(len(o["accounts"]["100"]["log"]), 1); o = s.go(2); s.assertIsNone(o["accounts"]["100"]["problem"]); s.assertGreater(o["accounts"]["100"]["contracts"], 0)
    def test_the_emergency_average_is_checked(s):
        kind = made_up(s.px); kind[1].closes = lambda o, now, days: [50000.0] * days; s.go2 = lambda **k: P.run(s.now, {**dict(as_of="2027-01-04", side=0, price=50000.0, ready=True, sizes=dict(rows=[dict(times=3, now=0)])), **k}, kind)
        s.assertIsNone(s.go2()["average"]); s.assertFalse(s.go2(average=52000.0)["average"]["average_ok"]); s.assertTrue(s.go2(average=50050.0)["average"]["average_ok"])
    def test_no_keys_in_the_repository(s):
        r = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); s.assertEqual([f for d, _, F in os.walk(r) for f in F if f == "keys.json"], [])

if __name__ == "__main__": unittest.main()

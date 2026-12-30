"""Tests against a made-up MEXC on this computer. It checks every signature and can fail in the ways a real exchange fails. No real orders."""
import hashlib, hmac, io, json, os, random, shutil, tempfile, threading, time, unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mexc")); import mexc_bot as B
B.PAUSE = 0; B.say = lambda t: None; B.where = lambda: "AU"
KEY, SECRET = "mx0test", "s3cret"

class Fake:
    """One futures account in hedge mode, cross margin."""
    def __init__(s, cash=1000.0, price=50000.0): s.cash, s.price, s.pos, s.avg = cash, price, {1: 0, 2: 0}, {1: 0.0, 2: 0.0}; s.mode = 1; s.fill = 1.0; s.lose = 0; s.refuse = None; s.other = []; s.open = []; s.orders = []; s.state = 0; s.status = None; s.opentype = 2; s.spread = .00001; s.skew = 0; s.lag = 0; s.old = None; s.book = {}; s.days = [price] * 50; s.gap = False; s.min = 0.0; s.slip = 0.0; s.deals = {}; s.locked = False; s.says = {}
    def equity(s): return s.cash + 1e-4 * (s.pos[1] * (s.price - s.avg[1]) - s.pos[2] * (s.price - s.avg[2]))
    def shown(s):
        """A slow exchange goes on showing the old position for a while."""
        if s.old and s.old[1] > 0: s.old[1] -= 1; return s.old[0]
        return s.pos
    def order(s, o):
        bid, ask = s.price * (1 - s.spread), s.price * (1 + s.spread); side, v = o["side"], o["vol"]; assert o["type"] == 3 and o["openType"] == 2 and o["positionMode"] == 1 and o["symbol"] == "BTC_USDT" and isinstance(v, int) and v > 0, o
        px = ask if side in (1, 2) else bid; assert (o["price"] >= px if side in (1, 2) else o["price"] <= px); assert abs(o["price"] / px - 1) < .0032; assert abs(o["price"] * 10 - round(o["price"] * 10)) < 1e-6
        if v * 1e-4 * s.price < s.min and (side in (1, 3) or v < s.pos[1] + s.pos[2]): return dict(success=False, code=7008, message=f"Cannot be less than the minimum order amount {s.min} USDT")
        if s.refuse: return dict(success=False, code=s.refuse, message="refused")
        s.old = [dict(s.pos), s.lag]; v = max(1, int(v * s.fill)); w = {1: 1, 4: 1, 2: 2, 3: 2}[side]; s.orders.append((side, v))
        if side in (2, 4):
            if v > s.pos[w]: return dict(success=False, code=2009, message="position not enough")
            s.cash += 1e-4 * v * (px - s.avg[w]) * (1 if w == 1 else -1); s.pos[w] -= v
        else:
            if (s.pos[w] + v) * 1e-4 * px / o["leverage"] > s.equity(): return dict(success=False, code=2005, message="balance insufficient")
            s.avg[w] = (s.avg[w] * s.pos[w] + px * v) / (s.pos[w] + v); s.pos[w] += v
        s.cash -= 1e-4 * v * px * .0008; s.book[o["externalOid"]] = v; s.deals[o["externalOid"]] = px * (1 + s.slip * (1 if side in (1, 2) else -1)); assert len(o["externalOid"]) <= 32; return dict(success=True, code=0, data=dict(orderId="1", ts=1))

class H(BaseHTTPRequestHandler):
    f = None
    def log_message(s, *a): pass
    def out(s, x, code=200): b = json.dumps(x).encode(); s.send_response(code); s.end_headers(); s.wfile.write(b)
    def do_GET(s): s.go("")
    def do_POST(s): s.go(s.rfile.read(int(s.headers["Content-Length"])).decode())
    def go(s, body):
        f, u = H.f, urlparse(s.path); p = u.path.replace("/api/v1/", ""); ok = lambda d: s.out(dict(success=True, code=0, data=d))
        if f.status: return s.out(f.says, f.status)
        if p.startswith("private/"):
            t = s.headers["Request-Time"]; good = hmac.new(SECRET.encode(), (KEY + t + (body or u.query)).encode(), hashlib.sha256).hexdigest()
            if s.headers["ApiKey"] != KEY or s.headers["Signature"] != good or abs(time.time() * 1000 + f.skew - int(t)) > 1e4: return s.out(dict(success=False, code=602, message="signature"))
            p = p[8:]
        if p == "contract/ping": return ok(int(time.time() * 1000 + f.skew))
        if p == "contract/detail": return ok(dict(symbol="BTC_USDT", state=f.state, contractSize=.0001, minVol=1, volUnit=1, priceUnit=.1, apiAllowed=True))
        if p == "contract/ticker": return ok(dict(symbol="BTC_USDT", bid1=round(f.price * (1 - f.spread), 1), ask1=round(f.price * (1 + f.spread) + .1, 1), fairPrice=f.price, lastPrice=f.price))
        if p == "contract/kline/BTC_USDT":
            q = parse_qs(u.query); a, z = int(q["start"][0]), int(q["end"][0]); assert q["interval"] == ["Min60"] and (z - a) / 3600 <= 2000; T = list(range(a, z + 3600, 3600)); D = {t: (f.days[(t - a) // 86400] if (t - a) // 86400 < len(f.days) else 1.0) if t % 86400 == 82800 else 7.0 for t in T}
            if f.gap: D.pop(a + 82800)
            return ok(dict(time=list(D), close=list(D.values())))
        if p == "contract/funding_rate/history": return ok(dict(resultList=[dict(symbol="BTC_USDT", fundingRate=.0001, settleTime=int(time.time() * 1000) + 1)]))
        if p == "position/position_mode": return ok(f.mode)
        if p == "position/change_position_mode":
            if f.locked or any(f.pos.values()): return s.out(dict(success=False, code=7001, message="close positions first"))
            f.mode = json.loads(body)["positionMode"]; return ok(None)
        if p == "order/list/open_orders": return ok(f.open)
        if p == "account/assets": return ok([dict(currency="BTC", equity=9), dict(currency="USDT", equity=f.equity())])
        if p == "position/open_positions": return ok([dict(symbol="BTC_USDT", positionType=w, openType=f.opentype, state=1, holdVol=v) for w, v in f.shown().items() if v] + f.other)
        if p.startswith("order/external/BTC_USDT/"):
            v = f.book.get(p.split("/")[-1]); return ok(dict(state=3, dealVol=v, dealAvgPrice=f.deals[p.split("/")[-1]], takerFee=.01, makerFee=0)) if v is not None else s.out(dict(success=False, code=2040, message="order not exist"))
        if p == "order/create":
            r = f.order(json.loads(body))
            if f.lose: f.lose -= 1; return s.out({}, 504)
            if r.get("success") is False: f.book.pop(json.loads(body)["externalOid"], None)
            return s.out(r)
        s.out({}, 404)

class T(unittest.TestCase):
    @classmethod
    def setUpClass(c): c.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=c.srv.serve_forever, daemon=True).start(); c.url = f"http://127.0.0.1:{c.srv.server_port}"
    @classmethod
    def tearDownClass(c): c.srv.shutdown()
    def setUp(s): s.dir = tempfile.mkdtemp(); s.keep = B.HERE; B.HERE = s.dir; H.f = s.f = Fake(); s.ex = B.Real(KEY, SECRET, s.url); s.ex.wait = 0; s.st = {}; s.now = datetime(2027, 1, 5, 1, 0, tzinfo=timezone.utc)
    def tearDown(s): B.HERE = s.keep; shutil.rmtree(s.dir)
    def page(s, size, **k):
        side = (size > 0) - (size < 0); return lambda: {**dict(as_of=(s.now - timedelta(days=1)).strftime("%Y-%m-%d"), side=side, price=s.f.price, ready=True, sizes=dict(rows=[dict(times=1, now=abs(size) / 3), dict(times=3, now=abs(size))])), **k}
    def go(s, size, **k): B.check(s.ex, s.st, s.now, lambda: B.write("state.json", s.st), 1000, s.page(size, **k)); s.now += timedelta(days=1)
    def net(s): return s.f.pos[1] - s.f.pos[2]

    def test_a_long_a_resize_a_short_and_cash(s):
        s.go(0); s.assertEqual(s.net(), 0); s.go(1.37); s.assertEqual(s.net(), 273 + (s.net() - 273) * (abs(s.net() - 273) <= 1)); n = len(s.f.orders); s.go(1.37); s.assertEqual(len(s.f.orders), n)      # same answer, no order
        a = s.net(); s.go(.9); s.assertLess(s.net(), a); s.assertGreater(s.net(), 0); s.go(-4); s.assertEqual(s.f.pos[1], 0); s.assertAlmostEqual(s.f.pos[2] * 1e-4 * s.f.price / s.f.equity(), 4, delta=.05); s.go(0); s.assertEqual(s.f.pos, {1: 0, 2: 0})
    def test_it_never_opens_above_the_limit(s):
        s.go(0); s.go(4); s.assertLessEqual(s.net() * 1e-4 * s.f.price / s.f.equity(), 4.02)
        with s.assertRaises(B.Stop): s.go(4.5)
    def test_a_lost_answer_cannot_double_a_trade(s):
        s.go(0); s.f.lose = 1; s.go(2); s.assertEqual(len(s.f.orders), 1); s.assertAlmostEqual(s.net(), 400, delta=2)
    def test_a_crash_after_the_order(s):
        s.go(0); real = s.ex.order
        def boom(*a): real(*a); raise KeyboardInterrupt
        s.ex.order = boom
        with s.assertRaises(KeyboardInterrupt): s.go(2)
        s.ex.order = real; s.st = B.read("state.json"); s.assertTrue(s.st["pending"]); s.go(2); s.assertEqual(len(s.f.orders), 1); s.assertFalse(s.st["pending"])
    def test_part_fills_are_finished(s):
        s.go(0); s.f.fill = .5
        try: s.go(2)
        except B.Stop: pass
        s.f.fill = 1; s.go(2); s.assertAlmostEqual(s.net(), 400, delta=5)
    def test_it_waits_on_bad_data(s):
        s.go(0)
        for k in (dict(ready=False), dict(as_of="2026-12-01"), dict(price=1.0), dict(sizes={}), dict(side=1)):
            with s.assertRaises(B.Stop): B.check(s.ex, s.st, s.now, lambda: None, 1000, s.page(0 if "side" in k else 2, **k))
        s.f.status = 500
        with s.assertRaises(B.Stop): s.go(2)
        s.f.status = None; s.f.state = 4
        with s.assertRaises(B.Stop): s.go(2)
        s.f.state = 0; s.f.spread = .01
        with s.assertRaises(B.Stop): s.go(2)
        s.assertEqual(s.f.orders, [])
    def test_it_stops_and_asks(s):
        for ch in (dict(mode=2, locked=True), dict(open=[1]), dict(other=[dict(symbol="ETH_USDT", positionType=1, openType=2, state=1, holdVol=3)]), dict(status=403), dict(cash=5000.0), dict(cash=5.0)):
            H.f = s.f = Fake(); s.f.__dict__.update(ch); s.st = {}
            with s.assertRaises(B.Halt, msg=str(ch)): s.go(0)
        H.f = s.f = Fake(); s.f.pos[1] = 5; s.st = {}
        with s.assertRaises(B.Halt): s.go(0)
    def test_a_liquidation_or_a_change_by_hand_stops_it(s):
        s.go(0); s.go(2); s.f.pos[1] = 0; n = len(s.f.orders)
        with s.assertRaises(B.Stop): s.go(2)                                                                # it looks again for 25 minutes before it raises the alarm
        s.st["odd"] -= 1600
        with s.assertRaises(B.Halt): s.go(2)
        s.assertEqual(len(s.f.orders), n)
    def test_a_refused_order_is_tried_again_later(s):
        s.go(0); s.f.refuse = 2005
        with s.assertRaises(B.Stop): s.go(2)
        s.f.refuse = None; s.go(2); s.assertAlmostEqual(s.net(), 400, delta=2); s.f.refuse = 2037
        for _ in range(3):
            with s.assertRaises(B.Stop): s.go(0)                                                            # a refused exit is tried again for as long as it takes
        s.f.refuse = None; s.go(0); s.assertEqual(s.net(), 0)
    def test_it_does_not_join_a_trade_half_way(s):
        s.go(2); s.go(1.5); s.assertEqual(s.f.orders, []); s.go(0); s.go(1); s.assertGreater(s.net(), 0)
    def dead(s, hour, get=None):
        """The page still shows an old answer, or does not answer."""
        t = s.now.replace(hour=hour); old = s.page(0, as_of="2026-12-01"); B.check(s.ex, s.st, t, lambda: B.write("state.json", s.st), 1000, get or old)
    def test_the_emergency_exit(s):
        for size, last in ((2, 40000.0), (-2, 60000.0)):
            H.f = s.f = Fake(); s.st = {}; s.now = datetime(2027, 1, 5, 1, tzinfo=timezone.utc); s.go(0); s.go(size); n = len(s.f.orders); had = s.net(); s.assertTrue(had)
            good = 50000 * (1.1 if size > 0 else .9); s.f.days = [50000.0] * 49 + [good]
            with s.assertRaises(B.Stop): s.dead(7)                                                           # right side of the average: it stays
            s.f.days[-1] = 50000 * (1 - .004 * (1 if size > 0 else -1))
            with s.assertRaises(B.Stop): s.dead(7)                                                           # too close to call
            s.f.days[-1] = last
            with s.assertRaises(B.Stop): s.dead(5)                                                           # too early in the day
            s.f.gap = True
            with s.assertRaises(B.Stop): s.dead(7)                                                           # past prices incomplete
            s.f.gap = False; s.assertEqual((len(s.f.orders), s.net()), (n, had))
            def down(): raise B.Halt("MEXC refused the connection (403)")
            s.dead(7, down); s.assertEqual((s.net(), len(s.f.orders)), (0, n + 1))
            with s.assertRaises(B.Stop): s.dead(8)
            s.go(size); s.go(size * .7); s.assertEqual((s.net(), len(s.f.orders)), (0, n + 1))               # the page is back with the old trade: it stays out
            s.go(0); s.go(size); s.assertTrue(s.net())                                                       # and joins the next one
    def test_the_emergency_exit_never_opens(s):
        s.go(0); s.f.days = [50000.0] * 49 + [90000.0]
        with s.assertRaises(B.Stop): s.dead(9)
        s.assertEqual(s.f.orders, [])
    def test_a_crash_inside_the_emergency_exit(s):
        s.go(0); s.go(2); s.f.days = [50000.0] * 49 + [40000.0]; real = s.ex.order; n = len(s.f.orders)
        def boom(*a): real(*a); raise KeyboardInterrupt
        s.ex.order = boom
        with s.assertRaises(KeyboardInterrupt): s.dead(7)
        s.ex.order = real; s.st = B.read("state.json"); s.go(2); s.assertEqual((s.net(), len(s.f.orders)), (0, n + 1)); s.assertFalse(s.st["joined"]); s.go(0); s.go(-1); s.assertLess(s.net(), 0)
    def test_the_phone_is_told_once_a_day(s):
        out = []; keep = B.tell; B.tell = out.append; h = 3600; z = 1e9
        try:
            B.fine(z); B.trouble("x", z + 5 * h); s.assertEqual(out, []); B.trouble("x", z + 6 * h); B.trouble("x", z + 7 * h); s.assertEqual(len(out), 1); B.trouble("x", z + 31 * h); s.assertEqual(len(out), 2); B.fine(z + 32 * h); s.assertEqual(out[-1], "Working again."); B.fine(z + 33 * h); B.trouble("x", z + 34 * h); s.assertEqual(len(out), 3)
        finally: B.tell = keep
    def test_the_daily_message(s):
        out = []; keep = B.phone; B.phone = lambda t, *a, **k: out.append(t) or True; d = lambda day, h=1: datetime(2026, 12, day, h, tzinfo=timezone.utc)
        ok = lambda day, size, holds=5.0: dict(day=f"2026-12-{day - 1:02d}", size=size, holds=holds if size else 0.0, joined=True, pending=False)
        try:
            B.report(ok(10, 0), now=d(10)); s.assertEqual(out, [])                                             # no phone set up
            B.write("settings.json", {**B.DEFAULTS, "phone_alerts": "bot-x"})
            def says(n, *w):
                s.assertEqual(len(out), n, out)
                for x in w: s.assertIn(x, out[-1])
            B.report(ok(10, 0), now=d(10)); says(1, "Nothing to do: it stays in cash"); B.report(ok(10, 0), now=d(10, 9)); says(1)
            B.report(ok(10, 0), now=d(11)); says(1)                                                            # yesterday's answer is not today's check
            B.report(ok(11, 1.38), now=d(11)); says(2, "Done: it changed to a long of 1.38"); B.report(ok(12, 1.38), now=d(12)); says(3, "Nothing to do: it keeps a long of 1.38")
            B.report(ok(12, 1.38), "late page", now=d(13)); says(3); B.report(ok(12, 1.38), "late page", now=d(13, 3)); says(4, "There is a problem", "late page"); B.report(ok(12, 1.38), "late page", now=d(13, 4)); says(4)
            B.report(ok(13, 0), now=d(13, 5)); says(5, "Done: the trade was closed"); B.report(ok(13, 0), "x", now=d(13, 7)); says(5)
            B.report({**ok(14, -2), "pending": True}, "MEXC refused the order", now=d(14)); says(6, "wants to change to a short of 2.00", "refused"); B.report(ok(14, -2), now=d(14, 2)); says(7, "Done: it changed to a short")
            B.report({**ok(14, -2), "halted": "look"}, "look", now=d(15, 0)); says(8, "stopped and needs you"); B.report(ok(15, 1, 0.0), now=d(15)); says(9, "smallest trade")
            B.phone = lambda *a, **k: False; B.report(ok(16, 0), now=d(16)); B.phone = lambda t, *a, **k: out.append(t) or True; B.report(ok(16, 0), now=d(16, 2)); says(10, "Done: the trade was closed")   # a message that did not go out is tried again
            B.phone = lambda *a, **k: 1 / 0; B.report(ok(17, 0), now=d(17)); s.assertFalse(any("$" in x for x in out))
        finally: B.phone = keep
    def test_the_daily_message_in_a_whole_run(s):
        out = []; keep = B.phone; s.now = datetime.now(timezone.utc); s.f.cash = 1000.0; B.write("settings.json", {**B.DEFAULTS, "phone_alerts": "bot-x"}); B.phone = lambda t, *a, **k: out.append(t) or True
        try:
            s.sig = s.page(0); s.cli("run"); s.cli("run"); s.assertEqual([x for x in out if x.startswith("Daily")], ["Daily check. Nothing to do: it stays in cash."])
        finally: B.phone = keep
    def test_a_surprise_does_not_end_the_bot(s):
        s.now = datetime.now(timezone.utc); s.sig = lambda: 1 / 0; s.f.cash = 1000.0; s.assertIn("Something unexpected: ZeroDivisionError", s.cli("run")); s.assertFalse(os.path.exists(B.path("LOCK"))); s.sig = s.page(0); s.assertIn("Holding cash", s.cli("run"))
    def test_the_sign_of_life(s):
        got = []
        class N(BaseHTTPRequestHandler):
            def log_message(s, *a): pass
            def go(s): got.append((s.command, s.path, s.headers["In"], s.rfile.read(int(s.headers["Content-Length"] or 0)).decode())); s.send_response(200); s.end_headers()
            do_POST = do_DELETE = go
        v = ThreadingHTTPServer(("127.0.0.1", 0), N); threading.Thread(target=v.serve_forever, daemon=True).start(); keep = B.PHONE; B.PHONE = f"http://127.0.0.1:{v.server_port}"
        try:
            s.assertEqual(B.alive(0), 0); s.assertEqual(got, [])                                             # no phone set up, nothing sent
            B.write("settings.json", {**B.DEFAULTS, "phone_alerts": "bot-x"}); t = B.alive(0); s.assertGreater(t, 0); s.assertEqual(B.alive(t), t); s.assertEqual(len(got), 1)
            s.assertEqual(got[0][:3], ("POST", "/bot-x/still-running", "3h")); s.assertIn("silent", got[0][3]); B.phone("", "/still-running", "DELETE"); s.assertEqual(got[1][0], "DELETE")
        finally: B.PHONE = keep; v.shutdown()
        s.assertNotEqual(B.PHONE[:16], "http://127.0.0.1")
    def test_a_wrong_secret(s):
        s.ex.secret = "x"
        with s.assertRaises(B.Refused): s.go(0)
    def test_real_money_needs_every_switch(s):
        s.assertFalse(B.account()[0].real); c = B.settings(); c["real_money"] = "yes"; B.write("settings.json", c)
        with s.assertRaises(B.Halt): B.account()
        for x in ("Canada", " canada "):
            c["country_i_am_in"] = x; B.write("settings.json", c)
            with s.assertRaises(B.Halt): B.account()
        c["country_i_am_in"] = "Australia"; B.write("settings.json", c)
        with s.assertRaises(B.Halt): B.account()                                                            # no keys yet
        B.write("keys.json", dict(key=KEY, secret=SECRET)); s.assertTrue(B.account()[0].real)
    def test_pretend_money_sends_nothing(s):
        s.ex = B.Pretend(1000, s.url); s.go(0); s.go(2); s.assertEqual(s.f.orders, []); s.assertAlmostEqual(s.ex.a["vol"], 400, delta=2); s.f.price = 55000; s.assertAlmostEqual(s.ex.equity(), 1000 + 200 - 1.6, delta=2); s.go(0); s.assertEqual(s.ex.a["vol"], 0)
    def test_a_slow_exchange_never_gets_the_order_twice(s):
        s.go(0); s.f.lag = 5; s.go(2); s.assertEqual(len(s.f.orders), 1); s.assertAlmostEqual(s.net(), 400, delta=2); s.go(-2); s.assertEqual(len(s.f.orders), 3); s.go(0); s.f.lag = 40; n = len(s.f.orders)
        with s.assertRaises(B.Stop): s.go(2)
        s.assertEqual(len(s.f.orders), n + 1)
        with s.assertRaises(B.Stop): s.go(2)
        s.assertEqual(len(s.f.orders), n + 1); s.f.old = None; s.f.lag = 0; s.go(2); s.assertEqual(len(s.f.orders), n + 1); s.assertAlmostEqual(s.net() * 5 / s.f.equity(), 2, delta=.03)
    def test_an_order_that_never_fills_is_not_repeated_at_once(s):
        s.go(0); keep = s.ex.order; sent = []; s.ex.order = lambda *a: sent.append(a)
        with s.assertRaises(B.Stop): s.go(2)
        s.assertEqual(len(sent), 1); s.ex.order = keep
        with s.assertRaises(B.Stop): s.go(2)
        s.assertEqual(s.f.orders, []); s.st["last"]["time"] -= B.GONE; s.go(2); s.assertAlmostEqual(s.net(), 400, delta=2)
    def test_answers_inside_an_error_page(s):
        s.go(0); s.f.status = 401; s.f.says = dict(success=False, code=402, message="API Key expired, please apply again")
        with s.assertRaisesRegex(B.Refused, "wrong or has expired"): s.go(2)
        s.f.status = 403; s.f.says = dict(success=False, code=406, message="ip")
        with s.assertRaisesRegex(B.Refused, "another internet address"): s.go(2)
        s.f.status = 429; s.f.says = dict(success=False, code=510, message="too often")
        with s.assertRaises(B.Stop): s.go(2)
        s.f.says = {}
        with s.assertRaises(B.Stop): s.go(2)
        s.f.status = None; s.go(2); n = len(s.f.orders); s.f.refuse = 510                                   # busy while closing: no alarm, and it goes on later
        with s.assertRaises(B.Stop): s.go(0)
        s.assertNotIn("halted", s.st); s.assertEqual(len(s.f.orders), n); s.f.refuse = None; s.st["last"]["time"] -= 121; s.go(0); s.assertEqual(s.net(), 0)
    def test_it_switches_to_hedge_mode_itself(s):
        s.f.mode = 2; s.go(0); s.assertEqual(s.f.mode, 1); s.go(1); s.assertGreater(s.net(), 0)
        H.f = s.f = Fake(); s.f.mode = 2; s.f.pos[1] = 3; s.st = {}
        with s.assertRaises(B.Halt): s.go(0)
        s.assertEqual(s.f.mode, 2)
    def test_the_smallest_order_in_dollars(s):
        s.f.min = 6.0; s.f.cash = 100.0; B.order_test(s.ex); s.assertEqual([v for _, v in s.f.orders], [2, 2, 2, 2])
        s.go(0); s.f.fill = .96; s.go(1.4); s.assertFalse(s.st["pending"]); a = s.net(); s.assertGreater(a, 24); s.f.fill = 1; n = len(s.f.orders); s.go(1.4); s.assertEqual((s.net(), len(s.f.orders)), (a, n)); s.go(0); s.assertEqual(s.net(), 0)       # a rest too small to trade is left
    def test_no_real_orders_from_a_barred_country(s):
        c = B.settings(); c.update(real_money="yes", country_i_am_in="Australia"); B.write("settings.json", c); B.write("keys.json", dict(key=KEY, secret=SECRET)); keep = B.where
        try:
            for code, ok in (("CA", False), ("US", False), ("AU", True), ("", True)):
                B.where = lambda: code; B._place[0] = 0.0
                if ok: s.assertTrue(B.account()[0].real)
                else:
                    with s.assertRaises(B.Halt): B.account()
        finally: B.where = keep; B._place[0] = 0.0
    def test_a_wrong_clock_is_corrected(s):
        s.f.skew = 9e5; s.go(0); s.go(1); s.assertGreater(s.net(), 0)
    def test_the_small_order_test(s):
        cost = B.order_test(s.ex); s.assertEqual([a for a, _ in s.f.orders], [1, 4, 3, 2]); s.assertTrue(all(v == 2 for _, v in s.f.orders)); s.assertEqual(s.f.pos, {1: 0, 2: 0}); s.assertLess(cost, .05); s.f.pos[1] = 3
        with s.assertRaises(B.Halt): B.order_test(s.ex)
    def cli(s, a, typed=()):
        import builtins, getpass; ks = (builtins.input, getpass.getpass, B.account); it = iter(typed); builtins.input = lambda *_: next(it); getpass.getpass = lambda *_: next(it); real = B.Real.__init__; pre = B.Pretend.__init__
        B.Real.__init__ = lambda o, k, x, api=None: (real(o, k, x, s.url), setattr(o, "wait", 0))[0]; B.Pretend.__init__ = lambda o, m, api=None: pre(o, m, s.url); h = B.http; B.http = lambda m, u, *z, **k: s.sig() if u.startswith(B.SIGNAL) else h(m, u, *z, **k); out = []; keep = B.say; B.say = out.append
        try: B.main(a); return " | ".join(out)
        finally: builtins.input, getpass.getpass, B.account = ks; B.Real.__init__ = real; B.Pretend.__init__ = pre; B.http = h; B.say = keep
    def test_from_setup_to_the_first_real_trade(s):
        s.f.cash = 100.0; s.now = datetime.now(timezone.utc); s.sig = s.page(0)
        s.cli("setup", ["real", "Canada", "100", "no"]); s.assertEqual(B.settings()["real_money"], "no")                                  # from Canada it stays on pretend money
        go = lambda *end: s.cli("setup", ["real", "Australia", "no", KEY, SECRET, *end]); real = lambda: B.settings()["real_money"]
        out = go("no thanks"); s.assertIn("Everything is ready", out); s.assertIn("OK    Country of this computer: AU", out); s.assertEqual(real(), "no"); s.assertEqual(s.f.orders, [])
        go("YES", "no"); s.assertEqual((real(), s.f.orders), ("no", []))                                                                  # no order test, no real money
        s.f.refuse = 6001; go("YES", "TEST"); s.assertEqual(real(), "no"); s.f.refuse = None                                              # a failed order test, no real money
        s.f.cash = 5.0; out = go("no"); s.assertIn("STOP  Money in the futures wallet", out); s.assertIn("Not ready yet", out); s.assertEqual(real(), "no"); s.f.cash = 100.0
        out = s.cli("setup", ["real", "Australia", "no", KEY, "typo", "keys", KEY, SECRET, "YES", "TEST"]); s.assertIn("STOP  The keys work", out); s.assertIn("The account works", out); s.assertEqual((real(), B.settings()["start_money"]), ("yes", 100.0)); s.assertIn("Everything is ready", s.cli("check"))
        n = len(s.f.orders); s.assertEqual(n, 4)
        next_ = lambda: (lambda x: (x.pop("decided", None), B.write("state.json", x)))(B.read("state.json")); s.assertIn("Holding cash", s.cli("run")); next_(); s.sig = s.page(1.37); s.assertIn("Buy", s.cli("run")); s.assertAlmostEqual(s.net() * 5 / s.f.equity(), 1.37, delta=.06); s.assertEqual(len(s.f.orders), n + 1)
        s.f.pos[1] = 0; s.assertIn("looks again", s.cli("run")); x = B.read("state.json"); x["odd"] -= 1600; B.write("state.json", x); s.assertIn("STOPPED", s.cli("run")); s.assertIn("STOPPED", s.cli("run")); s.assertIn("Ready again", s.cli("resume")); s.assertIn("Waiting", s.cli("run")); s.assertEqual(len(s.f.orders), n + 1)
        s.sig = s.page(0); s.cli("run"); next_(); s.sig = s.page(-2); s.cli("run"); s.assertLess(s.net(), 0); s.assertIn("Closed", s.cli("close", ["CLOSE"])); s.assertEqual(s.net(), 0); s.assertIn("STOP", s.cli("run"))
    def test_one_old_or_empty_answer_never_doubles_a_trade_or_raises_an_alarm(s):
        real = s.ex.position; q = []; s.ex.position = lambda: (lambda v: v if (x := q.pop(0) if q else None) is None else x)(real())
        s.go(0); q[:] = [None, None, None, None, 0.0, 0.0]; s.go(2); n = s.net(); s.assertAlmostEqual(n, 400, delta=2); s.assertEqual(len(s.f.orders), 1)      # the reading after the fill is old
        for at in range(12): q[:] = [None] * at + [0.0]; s.go(2); s.assertEqual((s.net(), len(s.f.orders)), (n, 1))
        for at in range(12): q[:] = [None] * at + [0.0]; s.go(1); s.go(2); s.assertLessEqual(s.net(), 401)
    def test_a_close_that_does_not_finish_is_never_undone(s):
        s.now = datetime.now(timezone.utc); s.sig = s.page(0); B.write("settings.json", {**B.DEFAULTS, "real_money": "yes", "country_i_am_in": "Australia", "start_money": 1000}); B.write("keys.json", dict(key=KEY, secret=SECRET)); s.cli("run"); x = B.read("state.json"); x.pop("decided"); B.write("state.json", x); s.sig = s.page(2); s.cli("run"); s.assertGreater(s.net(), 390)
        s.f.refuse = 2037; s.assertIn("NOT CLOSED YET", s.cli("close", ["CLOSE"])); s.assertGreater(s.net(), 390); s.assertIn("refused", s.cli("run")); s.f.refuse = None; s.assertIn("Everything is in cash", s.cli("run")); s.assertEqual(s.net(), 0); s.cli("run"); s.assertEqual(s.net(), 0)
        s.cli("resume"); s.assertIn("Waiting", s.cli("run")); s.assertEqual(s.net(), 0)
    def test_setup_cannot_abandon_a_real_trade(s):
        s.now = datetime.now(timezone.utc); B.write("settings.json", {**B.DEFAULTS, "real_money": "yes", "country_i_am_in": "Australia"}); B.write("state.json", dict(holds=59.0, goal=59.0, size=3.0)); s.cli("setup", ["no"]); s.assertEqual(B.settings()["real_money"], "yes"); s.assertEqual(B.read("state.json")["holds"], 59.0)
    def test_an_exit_is_finished_while_the_page_is_down(s):
        s.go(0); s.go(3); s.assertGreater(s.net(), 590); s.f.refuse = 2037
        with s.assertRaises(B.Stop): s.go(0)
        s.f.refuse = None; down = lambda: (_ for _ in ()).throw(B.Stop("down"))
        with s.assertRaises(B.Stop): B.check(s.ex, s.st, s.now + timedelta(days=2), lambda: None, 1000, down)
        s.assertEqual(s.net(), 0); s.go(0); s.f.refuse = 2037
        with s.assertRaises(B.Stop): s.go(2)
        s.f.refuse = None
        with s.assertRaises(B.Stop): B.check(s.ex, s.st, s.now + timedelta(days=2, hours=7), lambda: None, 1000, down)
        s.assertEqual((s.net(), s.st["pending"], s.st["size"]), (0, False, 0)); s.go(0); s.assertEqual(s.net(), 0); s.go(2); s.assertGreater(s.net(), 390)      # an old decision to buy is dropped until the page asks for it again
    def test_an_interrupted_exit_goes_on_after_a_jump(s):
        for size, move in ((3, .74), (-3, 1.26)):
            H.f = s.f = Fake(); s.st = {}; s.now = datetime(2027, 1, 5, 1, tzinfo=timezone.utc); s.go(0); s.go(size); p = s.f.price; s.f.price = p * move; pg = s.page(-size, price=p); s.f.refuse = 510
            check = lambda: B.check(s.ex, s.st, s.now, lambda: None, 1000, pg); s.assertRaises(B.Stop, check); s.assertTrue(s.net()); s.f.refuse = None
            if s.st.get("last"): s.st["last"]["time"] -= 700
            s.assertRaises(B.Stop, check); s.assertEqual(s.net(), 0); s.assertRaises(B.Stop, check); s.assertEqual(s.net(), 0)      # closed, and the new trade waits
    def test_the_minutes_after_midnight_never_close_a_good_trade(s):
        for hour in (0, 7):
            H.f = s.f = Fake(); s.st = {}; s.now = datetime(2027, 1, 5, 1, tzinfo=timezone.utc); s.go(0); s.go(1); had = s.net(); s.f.refuse = 2005; s.assertRaises(B.Stop, s.go, 1.4); s.f.refuse = None; s.now += timedelta(days=1)
            old = s.page(1.4, as_of=(s.now - timedelta(days=2)).strftime("%Y-%m-%d")); s.assertRaises(B.Stop, B.check, s.ex, s.st, s.now.replace(hour=hour, minute=5), lambda: None, 1000, old); s.assertEqual(s.net(), had)
            if hour: s.assertFalse(s.st["pending"]); s.assertAlmostEqual(s.st["size"], 1, delta=.02)
            s.go(1.4); s.assertAlmostEqual(s.net(), 279, delta=3)
    def test_one_decision_a_day(s):
        again = lambda size: (setattr(s, "now", s.now - timedelta(days=1)), s.go(size)); s.go(0); s.go(2); n = s.net(); k = len(s.f.orders)
        for x in (0.0, 2, 0.0, 2, -2): again(x)
        s.assertEqual((s.net(), len(s.f.orders)), (0, k + 1)); s.go(2); s.assertAlmostEqual(s.net(), n, delta=3)
    def test_a_crash_never_blocks_the_exit(s):
        s.go(0); s.go(2); s.f.price *= .7; far = dict(price=50000.0); s.go(0, **far); s.assertEqual(s.net(), 0)
        with s.assertRaises(B.Stop): s.go(2, **far)
        s.assertEqual(s.net(), 0); s.f.price = 50000.0; s.go(2); s.f.price *= .7; s.go(-2, **far); s.assertEqual(s.net(), 0)
    def test_an_order_mexc_loses_sight_of(s):
        s.go(0); fate = s.ex.fate; s.ex.fate = lambda t: None; s.st["x"] = 1
        with s.assertRaises(B.Stop): s.go(2)
        s.st["last"]["time"] -= 700; s.go(2); s.assertAlmostEqual(s.net(), 400, delta=2); s.assertEqual(len(s.f.orders), 1)
    def test_messages_say_when_it_is_pretend(s):
        got = []; keep = B.urllib.request.urlopen; B.urllib.request.urlopen = lambda q, **k: got.append(q.data.decode()) or io.BytesIO()
        try:
            B.write("settings.json", {**B.DEFAULTS, "phone_alerts": "x"}); B.phone("hello"); B.write("settings.json", {**B.DEFAULTS, "phone_alerts": "x", "real_money": "yes"}); B.phone("hello"); s.assertEqual(got, ["(Pretend money) hello", "hello"]); B.stopped(); B.stopped(); s.assertEqual(len(got), 3)
        finally: B.urllib.request.urlopen = keep
    def test_the_rehearsal(s):
        B.write("state.json", {"holds": 0}); cost = B.rehearse(s.ex); s.assertEqual(s.net(), 0); s.assertEqual([o[0] for o in s.f.orders], [1, 4, 4, 4, 3, 2, 2]); s.assertAlmostEqual(cost, 13, delta=3); s.assertFalse(os.path.exists(B.path("rehearsal.json"))); s.assertEqual(B.LABEL, ""); s.assertEqual(B.read("state.json"), {"holds": 0})
        with open(B.path("trades.csv")) as f: s.assertEqual(f.read().count("Rehearsal: "), 7)
        s.assertAlmostEqual(s.f.orders[0][1] * 1e-4 * s.f.price / 1000, 4, delta=.02)
    def test_a_rehearsal_that_fails_is_closed(s):
        real = s.ex.order
        for at in range(1, 7):
            for how in (B.Refused("9: no"), KeyboardInterrupt(), SystemExit(1), B.Halt("x")):
                n = [0]
                def boom(*a):
                    n[0] += 1
                    if n[0] == at: raise how
                    return real(*a)
                s.ex.order = boom
                try: B.rehearse(s.ex)
                except (B.Stop, type(how)): pass
                if os.path.exists(B.path("rehearsal.json")):      # nobody knows whether the last order went out, so the bot closes it ten minutes later
                    st = B.read("rehearsal.json"); st["last"]["time"] -= 700; B.write("rehearsal.json", st); s.ex.order = real; B.tidy(s.ex)
                s.assertEqual(s.f.pos, {1: 0, 2: 0}); s.assertFalse(os.path.exists(B.path("rehearsal.json"))); s.assertEqual(B.LABEL, "")
        s.ex.order = real
    def test_a_rehearsal_cut_by_a_power_cut_is_closed_by_the_bot(s):
        keep = B.finish_close, B.account
        def dead(*a): raise B.Stop("no power")
        real = s.ex.order; n = [0]
        def boom(*a):
            r = real(*a); n[0] += 1
            if n[0] == 5: raise KeyboardInterrupt
            return r
        s.ex.order = boom; B.finish_close = dead
        try: s.assertRaises(B.Stop, B.rehearse, s.ex)
        finally: B.finish_close = keep[0]; s.ex.order = real
        s.assertLess(s.net(), 0); s.assertTrue(os.path.exists(B.path("rehearsal.json"))); B.account = lambda: (s.ex, "state.json", 1000); g = B.signal; B.signal = lambda *a: dict(day="x", size=0.0, price=s.f.price)
        try: B.once()
        finally: B.account = keep[1]; B.signal = g
        s.assertEqual(s.net(), 0); s.assertFalse(os.path.exists(B.path("rehearsal.json"))); s.assertEqual(B.read("state.json")["holds"], 0); s.assertIsNone(B.read("state.json").get("halted"))
    def test_the_rehearsal_waits_when_mexc_is_busy(s):
        real = B.http; random.seed(5); n = [0]
        keep = B.gone; B.gone = lambda o: bool(o.get("busy")) or keep(o)      # without the real minute
        def busy(m, u, *a, **k):
            if random.random() < .12: n[0] += 1; return dict(success=False, code=510, message="Requests are too frequent")
            return real(m, u, *a, **k)
        B.http = busy
        try:
            for _ in range(8): s.assertGreater(B.rehearse(s.ex), 0); s.assertEqual(s.net(), 0); s.assertFalse(os.path.exists(B.path("rehearsal.json")))
        finally: B.http = real; B.gone = keep
        s.assertGreater(n[0], 30); s.assertEqual(len(s.f.orders), 56)
    def test_a_busy_answer_that_was_wrong_cannot_double_a_trade(s):
        s.go(0); real = B.http; n = [0]
        def liar(m, u, *a, **k):
            j = real(m, u, *a, **k)
            if "order/create" in u and not n[0]: n[0] = 1; return dict(success=False, code=510, message="busy")
            return j
        B.http = liar
        try: s.go(2)
        finally: B.http = real
        s.assertFalse(s.st["pending"]); s.assertEqual(len(s.f.orders), 1); s.assertAlmostEqual(s.net(), 400, delta=2)
    def test_the_rehearsal_command(s):
        import builtins; keep = B.account, builtins.input; B.account = lambda: (s.ex, "state.json", 1000)
        try:
            builtins.input = lambda q="": "no"; s.assertFalse(B.main("rehearse")); s.assertEqual(s.f.orders, []); builtins.input = lambda q="": "REHEARSE"; s.assertTrue(B.main("rehearse")); s.assertEqual(s.net(), 0)
            B.write("state.json", {"holds": 5}); s.assertRaises(B.Halt, B.main, "rehearse"); B.write("state.json", {}); open(B.path("STOP"), "w").close(); s.assertRaises(B.Halt, B.main, "rehearse"); s.assertFalse(os.path.exists(B.path("running.lock")))
        finally: B.account, builtins.input = keep
    def test_the_rehearsal_with_a_bad_connection(s):
        real = s.ex.order; random.seed(2)
        def bad(*a): s.f.lose = random.random() < .3; s.f.fill = random.choice((1.0, .7)); s.f.lag = random.randint(0, 2); return real(*a)
        s.ex.order = bad
        for _ in range(15):
            try: B.rehearse(s.ex)
            except B.Stop: s.f.lose = 0; s.f.lag = 0; B.tidy(s.ex) if os.path.exists(B.path("rehearsal.json")) else None
            s.assertEqual(s.net(), 0)
        s.ex.order = real
    def test_a_computer_that_is_on_part_of_the_day(s):
        got = []; keep = B.phone; B.phone = lambda t, end="", method="POST", **h: got.append((t, h.get("In"))) or True
        try:
            B.write("settings.json", {**B.DEFAULTS, "phone_alerts": "x"}); B.alive(0); s.assertEqual(got[-1][1], "3h"); B.write("settings.json", {**B.DEFAULTS, "phone_alerts": "x", "computer_is_on": "part of the day"}); B.alive(0); s.assertEqual(got[-1][1], "25h"); s.assertIn("turn it on", got[-1][0])
            n = len(got); B.fine(0); B.trouble("x", 22 * 3600); s.assertEqual(len(got), n); B.trouble("x", 31 * 3600); s.assertEqual(len(got), n + 1)
        finally: B.phone = keep
    def watch(s, size, price=None, order_price=None, **k):
        """One day: the page's closing price, then a check and the comparison. The clock of the orders is put right after that close."""
        s.f.price = price or s.f.price; pg = s.page(size, **k)(); s.f.price = order_price or s.f.price; keep = B.time.time; at = s.now.timestamp() + s.late * 60 - 3600
        B.time.time = lambda: at
        try: s.ex.off = None; B.check(s.ex, s.st, s.now, lambda: B.write("state.json", s.st), None, lambda: pg)
        finally: B.time.time = keep; s.ex.off = None
        B.score(s.ex, s.st); s.now += timedelta(days=1); return B.read("score.json")
    def told(s):
        s.late = 5; s.said = []; keep = B.tell; B.tell = s.said.append; s.addCleanup(lambda: setattr(B, "tell", keep))
    def test_a_good_trade_matches_the_plan(s):
        s.told(); s.watch(0); s.watch(2, 50000); s.watch(2, 55000); s.watch(1.5, 60000); s.watch(1.5, 61000); a = s.watch(0, 63000); s.assertEqual(len(a["trades"]), 1); x = a["trades"][0]; s.assertAlmostEqual(x["plan"], x["got"], delta=1.0); s.assertGreater(x["got"], 40); s.assertEqual(x["orders"], 3); s.assertEqual(a.get("warnings", []), []); s.assertAlmostEqual(a["ratio"], 1, delta=.01); s.assertIn("Trade finished", s.said[-1])
        with open(B.path("fills.csv")) as f: s.assertEqual(len(f.readlines()), 4)
        s.watch(-3, 60000); a = s.watch(0, 50000); s.assertEqual(len(a["trades"]), 2); s.assertAlmostEqual(a["trades"][1]["plan"], 50, delta=2); s.assertAlmostEqual(a["trades"][1]["got"], a["trades"][1]["plan"], delta=1)
    def test_straight_from_a_long_to_a_short(s):
        s.told(); s.watch(0); s.watch(2, 50000); s.watch(-2, 55000); a = s.watch(0, 50000); s.assertEqual([x["side"] for x in a["trades"]], [1, -1]); [s.assertAlmostEqual(x["plan"], x["got"], delta=1.2) for x in a["trades"]]
    def test_late_and_dear_orders_are_reported(s):
        s.told(); s.watch(0); s.late = 180; a = s.watch(2, 50000, 51000); w = a["warnings"][0][1]; s.assertIn("3.0 hours after", w); s.assertIn("moved 2.0% against", w); s.late = 5; s.f.slip = .004; a = s.watch(1, 52000); s.assertIn("0.40% worse", a["warnings"][-1][1])
    def test_money_in_and_out_is_not_a_gap(s):
        s.told(); s.watch(0); s.f.cash = 3000; a = s.watch(0); s.assertEqual(a["ratio"], 1); s.watch(1, 50000); s.f.cash += 50; a = s.watch(1, 50000); s.assertAlmostEqual(a["ratio"], 1, delta=.005); s.assertEqual(a.get("warnings", []), [])
        s.f.cash += 0; B.rebase(s.ex); was = a["ratio"]; s.f.cash -= 40; a = s.watch(1, 50000); s.assertAlmostEqual(a["ratio"], was, delta=.002)
    def test_a_trade_that_was_missed_is_seen(s):
        s.told(); s.watch(0); s.watch(2, 50000); s.f.pos = {1: 0, 2: 0}; s.f.cash = s.f.equity(); s.st["holds"] = 0.0; s.f.price = 53000; B.score(s.ex, s.st); a = B.read("score.json"); s.assertTrue(any("size does not match" in w[1] for w in a["warnings"])); s.assertTrue(any("behind the plan" in w[1] for w in a["warnings"])); n = len(a["warnings"]); B.score(s.ex, s.st); s.assertEqual(len(B.read("score.json")["warnings"]), n)
    def test_a_trade_under_way_at_the_start_is_not_counted(s):
        s.told(); s.watch(3, 50000); a = s.watch(3, 60000); s.assertEqual((a["v"], a["ratio"], a.get("warnings")), (1.0, 1.0, None)); s.watch(0, 60000); a = s.watch(2, 60000); s.assertEqual(a["k"], 2); s.assertIsNone(a.get("warnings"))
    def test_a_smaller_long_never_buys(s):
        s.told(); s.watch(0); s.watch(3, 50000); n = s.net(); s.watch(3, 75000); a = s.watch(2.5, 80000); s.assertEqual(s.net(), n); s.assertEqual(len(s.f.orders), 1); s.assertFalse(s.st["pending"]); s.assertEqual(a.get("warnings", []), []); s.assertAlmostEqual(a["ratio"], 1, delta=.01)      # 3 times has shrunk to about 1.7 by itself, so 2.5 would be a purchase
        s.watch(1, 80000); s.assertLess(s.net(), n); s.assertGreater(s.net(), 0); s.watch(-2, 78000); m = s.net(); s.watch(-3, 78000); s.assertLess(s.net(), m)      # a real cut still sells, and a short may still grow
    def test_a_half_filled_opening_is_still_finished_after_a_cut(s):
        s.go(0); s.f.fill = .05
        try: s.go(3)
        except B.Stop: pass
        s.f.fill = 1; half = s.net(); s.assertTrue(s.st["pending"]); s.go(2.4); s.assertGreater(s.net(), half); s.assertAlmostEqual(s.net() * 1e-4 * s.f.price / s.f.equity(), 2.4, delta=.03)
    def lev(s): return s.net() * 1e-4 * s.f.price / s.f.equity()
    def real(s, size, real): return lambda: {**(p := s.page(size)()), "sizes": dict(rows=[{**r, "real": real} for r in p["sizes"]["rows"]])}
    def on(s, get): B.check(s.ex, s.st, s.now, lambda: B.write("state.json", s.st), 1000, get); s.now += timedelta(days=1)
    def test_someone_late_opens_at_what_the_plan_holds_now(s):
        s.go(0); s.on(s.real(4, 1.85)); s.assertAlmostEqual(s.lev(), 1.85, delta=.02); n = s.net(); s.on(s.real(4, 1.9)); s.assertEqual(s.net(), n); s.on(s.real(2.4, 1.85)); s.assertEqual(s.net(), n)
        s.on(s.real(3, 1.85)); s.assertAlmostEqual(s.net(), n, delta=6)                    # the page going back up does not buy up to the bigger size either
        for bad in (0, 4.5, -1): s.assertRaises(B.Stop, B.signal, s.now, s.real(4, bad))
    def test_an_opening_that_waited_is_worked_out_again(s):
        s.go(0); s.f.refuse = 2005; s.assertRaises(B.Stop, s.go, 4); s.f.refuse = None; s.f.price *= 1.15; s.go(4); s.assertLess(abs(s.lev()), 4.03); s.assertGreater(s.lev(), 3.9)
        for fall in (.94, .92):
            H.f = s.f = Fake(); s.st = {}; s.go(0); s.go(4); s.f.refuse = 510; s.assertRaises(B.Stop, s.go, -4); s.f.refuse = None; s.st["last"]["time"] -= 700; s.f.price *= fall; s.go(-4); s.assertAlmostEqual(s.lev(), -4, delta=.04); s.assertFalse(s.st["pending"])
    def test_an_empty_answer_never_counts_as_closed(s):
        real = s.ex.position
        for k in (1, 2, 3, 5):
            s.f.pos[1] = 790; s.f.avg[1] = s.f.price; q = [0.0] * k; s.ex.position = lambda: q.pop(0) if q else real(); st = dict(day="x", size=4.0, holds=790.0, goal=790.0, pending=False); f = lambda: B.finish_close(s.ex, st, lambda: None)
            s.assertRaises(B.Stop, f); s.assertEqual(s.net(), 790); f(); s.assertEqual(s.net(), 0)
    def test_a_rehearsal_never_closes_somebody_elses_trade(s):
        s.f.pos[1] = 100; s.f.avg[1] = s.f.price; s.assertRaises(B.Halt, B.rehearse, s.ex); s.assertEqual((s.net(), s.f.orders), (100, [])); s.assertFalse(os.path.exists(B.path("rehearsal.json")))
    def test_an_order_that_is_still_live_is_never_sent_again(s):
        s.go(0); pr = s.ex.private; sent = []; s.ex.order = lambda *a: sent.append(a); s.ex.private = lambda m, p, x=None: dict(state=2, dealVol=0) if p.startswith("order/external") else pr(m, p, x)
        s.assertRaises(B.Stop, s.go, 2); s.st["last"]["time"] -= 700; s.assertRaises(B.Stop, s.go, 2); s.assertEqual(len(sent), 1)
    def test_a_live_closing_order_never_traps_the_exit(s):
        s.go(0); s.go(3); order, pr = s.ex.order, s.ex.private; s.ex.order = lambda *a: None; s.ex.private = lambda m, p, x=None: dict(state=2, dealVol=0) if p.startswith("order/external") else pr(m, p, x)
        s.assertRaises(B.Stop, s.go, 0); s.assertGreater(s.net(), 0); s.st["last"]["time"] -= 700; s.ex.order = order; s.ex.private = lambda m, p, x=None: dict(state=2, dealVol=0) if p.startswith("order/external") and not s.f.book.get(p.split("/")[-1]) else pr(m, p, x); s.go(0); s.assertEqual(s.net(), 0)
    def test_an_empty_wallet_answer_decides_nothing(s):
        real = s.ex.equity; zero = lambda: 0.0
        for a, b in ((0, 3), (3, 2), (-3, -2)):
            H.f = s.f = Fake(); s.st = {}; s.ex.equity = real; s.go(0); s.go(a) if a else None; n = s.net(); s.ex.equity = zero; s.assertRaises(B.Stop, s.go, b); s.assertEqual(s.net(), n); s.ex.equity = real; s.go(b); s.assertAlmostEqual(s.lev(), b, delta=.03)
        s.ex.equity = zero; s.go(0); s.assertEqual(s.net(), 0); s.ex.equity = real; pr = s.ex.private; s.ex.private = lambda m, p, x=None: [] if p == "account/assets" else pr(m, p, x); s.assertRaises(B.Stop, s.ex.equity)      # an exit never waits for the wallet
    def test_money_in_or_out_during_a_trade(s):
        s.told(); s.watch(0); s.watch(3, 50000); s.f.cash += 500; a = s.watch(3, 50000); s.assertAlmostEqual(a["ratio"], 1, delta=.01); s.f.cash -= 600; a = s.watch(3, 50500); s.assertAlmostEqual(a["ratio"], 1, delta=.03); s.assertFalse([x for x in a["warnings"] if "behind" in x[1]])
    def test_a_second_cut_after_an_unknown_one(s):
        s.go(0); s.go(3); f = s.ex.fate; s.f.lose = 1; s.ex.fate = lambda t: None; s.assertRaises(B.Stop, s.go, 2); n = s.net(); s.ex.fate = f; s.f.price *= 1.3; s.go(1.9); s.assertEqual(s.net(), n)
    def test_a_lock_belongs_to_one_copy(s):
        p = B.lock(); os.utime(p, (time.time() - 500,) * 2); B.beat(); s.assertLess(time.time() - os.path.getmtime(p), 5)
        with open(p, "w") as f: f.write("1")
        os.utime(p, (time.time() - 500,) * 2); B.beat(); s.assertGreater(time.time() - os.path.getmtime(p), 400); B.unlock(p); s.assertTrue(os.path.exists(p)); os.remove(p)
    def test_a_missed_day_is_reported(s):
        s.told(); s.watch(0); s.now += timedelta(days=2); a = s.watch(0); s.assertIn("2 days were missed", a["warnings"][-1][1]); s.assertEqual(len(a["warnings"]), 1); s.assertEqual(len(s.watch(0)["warnings"]), 1)
    def test_the_comparison_can_never_stop_a_trade(s):
        s.told(); s.watch(0)
        with open(B.path("score.json"), "w") as f: f.write("broken")
        keep = B.closed; B.closed = lambda d: 1 / 0
        try: s.late = 5; s.f.price = 50000; B.check(s.ex, s.st, s.now, lambda: None, None, s.page(2)); B.score(s.ex, s.st); s.assertAlmostEqual(s.net(), 400, delta=3)
        finally: B.closed = keep
    def test_two_copies(s):
        p = B.lock()
        with open(p, "w") as f: f.write(str(os.getpid()))
        os.remove(B.lock())                                # a number that is my own is left over from before a reboot
        import subprocess
        for name, alive in (("mexc_bot.py", True), ("other.py", False)):
            with open(os.path.join(B.HERE, name), "w") as f: f.write("import time; time.sleep(60)")
            q = subprocess.Popen([sys.executable, os.path.join(B.HERE, name)]); time.sleep(.3)
            try:
                with open(p, "w") as f: f.write(str(q.pid))
                if alive: s.assertRaises(B.Stop, B.lock)
                else: B.lock()
            finally: q.kill(); q.wait()
        os.remove(p)
    def test_eight_years_of_answers(s):
        """Every daily answer since 2019 at the real closing prices, with one in ten runs failing somewhere. The account must end where a perfect one ends."""
        p = os.environ.get("REPLAY")
        if not p: s.skipTest("needs the price file")
        s.replay(p, 1000.0); H.f = s.f = Fake(cash=100.0); s.st = {}; s.replay(p, 100.0)
    def replay(s, p, money):
        with open(p) as f: rows = json.load(f)
        random.seed(4); s.f.spread = 1e-9; eq, q, k, last = money, 0.0, 0.0, rows[0][1]; off = 0
        for day, price, size in rows:
            s.f.price = price; s.now = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1, hours=1); eq += q * (price - last); last = price
            if abs(size - k) > 5e-4: n = size * eq / price; n = min(n, q) if n > 0 and q > 0 else n; eq -= abs(n - q) * price * .0008; q, k = n, size
            for _ in range(8):
                bad = random.random(); s.f.lose = bad < .03; s.f.status = 500 if .03 < bad < .06 else None; s.f.fill = .6 if .06 < bad < .1 else 1.0
                try: B.check(s.ex, s.st, s.now, lambda: B.write("state.json", s.st), 1000, s.page(size)); break
                except B.Stop: s.f.status = None
            s.f.status = None; s.f.lose = 0; have = s.net() * 1e-4 * price; off = max(off, abs(have - q * price * s.f.equity() / eq) / s.f.equity()); s.assertGreater(s.f.equity(), 0)
        print(f"\n  {len(rows)} days, {len(s.f.orders)} orders, bot ${s.f.equity():,.0f}, perfect ${eq:,.0f}, largest size gap {off:.3f}"); s.assertLess(abs(s.f.equity() / eq - 1), .10); s.assertLess(off, .12)

if __name__ == "__main__": unittest.main()

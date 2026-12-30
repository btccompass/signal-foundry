"""Tests of the long-term bot against a made-up MEXC with two wallets, spot orders, transfers and two kinds of futures. No real orders."""
import contextlib, hashlib, hmac, io, json, os, random, shutil, sys, tempfile, threading, time, unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import numpy as np
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path[:0] = [R, os.path.join(R, "mexc")]
import hold_bot as L, mexc_bot as B
KEY, SECRET = "mx0long", "s3cret"

class Clock:
    """The bot's own clock, so a two-minute wait costs nothing."""
    def __init__(s): s.t = 1.8e9
    def time(s): s.t += .05; return s.t
    def sleep(s, x): s.t += x

class Fake:
    def __init__(s, usdt=1000.0, price=50000.0, clock=None):
        s.w = dict(usdt=usdt, btc=0.0, fusdt=0.0, fbtc=0.0); s.ci = s.cs = 0; s.pi = s.ps = 0.0; s.price = price; s.clock = clock or time; s.fill = 1.0; s.lag = 0; s.seen = []; s.book = {}; s.lose = s.drop = 0; s.refuse = None; s.blind = 0; s.log = []; s.other = []; s.fee = .0005; s.ffee = .0008; s.mode = 1; s.days = None; s.spread = 1e-5; s.err = None
    def px(s): return s.price * (1 - s.spread), s.price * (1 + s.spread)
    def upnl(s): return (s.ci * 100 * (1 / s.pi - 1 / s.price) if s.ci else 0.0, s.cs * 1e-4 * (s.ps - s.price) if s.cs else 0.0)
    def state(s):
        b, u = s.upnl(); return dict(s.w, ci=s.ci, cs=s.cs, eb=s.w["fbtc"] + b, eu=s.w["fusdt"] + u, ub=b, uu=u, ab=max(0, s.w["fbtc"] + min(b, 0) - (s.ci * 100 / s.pi / 5 if s.ci else 0)), au=max(0, s.w["fusdt"] + min(u, 0) - s.cs * 1e-4 * s.ps / 5))
    def total(s): x = s.state(); return (x["btc"] + x["eb"]) * s.price + x["usdt"] + x["eu"]
    def shown(s):
        """A slow exchange shows the old account for a while."""
        t = s.clock.time(); s.seen = [q for q in s.seen if q[0] > t]; return s.seen[0][1] if s.seen else s.state()
    def change(s):
        if s.lag: s.seen.append((s.clock.time() + s.lag, s.state()))
    def spot(s, q):
        b, a = s.px(); buy = q["side"] == "BUY"; n, p = float(q["quantity"]), float(q["price"]); assert q["type"] == "IMMEDIATE_OR_CANCEL" and q["symbol"] == "BTCUSDT" and len(q["newClientOrderId"]) <= 32; k = a if buy else b
        assert (p >= k if buy else p <= k) and abs(p / k - 1) < .0045, (p, k); assert len(q["quantity"].split(".")[1]) <= 6 and len(q["price"].split(".")[1]) <= 2
        if n * p < 1: return 400, dict(code=30002, msg="The minimum transaction volume cannot be less than : 1USDT")
        if buy and n * p > s.w["usdt"] + 1e-6 or not buy and n > s.w["btc"] + 1e-9: return 400, dict(code=30004, msg="Insufficient position")
        s.change(); n = round(n * s.fill, 6); s.w["btc"] += n if buy else -n; s.w["usdt"] += -n * k * (1 + s.fee) if buy else n * k * (1 - s.fee); s.book[q["newClientOrderId"]] = n; s.log.append((q["side"], n)); return 200, dict(symbol="BTCUSDT", orderId="C02__1", price=q["price"], origQty=q["quantity"])
    def future(s, o):
        b, a = s.px(); assert o["type"] == 3 and o["openType"] == 2 and o["positionMode"] == 1 and isinstance(o["vol"], int) and o["vol"] > 0 and len(o["externalOid"]) <= 32; side, v, up = o["side"], o["vol"], o["side"] in (1, 2); k = a if up else b; assert (o["price"] >= k if up else o["price"] <= k) and abs(o["price"] / k - 1) < .0045; no = lambda c, m: dict(success=False, code=c, message=m); v = max(1, int(v * s.fill)); x = s.state()
        if o["symbol"] == "BTC_USD":
            assert side in (1, 4)
            if side == 1:
                if v * 100 / k / o["leverage"] > x["ab"]: return no(2005, "balance insufficient")
                s.change(); s.pi = (s.ci + v) / ((s.ci / s.pi if s.ci else 0) + v / k); s.ci += v
            else:
                if v > s.ci: return no(2009, "position not enough")
                s.change(); s.w["fbtc"] += v * 100 * (1 / s.pi - 1 / k); s.ci -= v
            s.w["fbtc"] -= v * 100 / k * s.ffee
        else:
            assert o["symbol"] == "BTC_USDT" and side in (2, 3)
            if side == 3:
                if v * 1e-4 * k / o["leverage"] > x["au"]: return no(2005, "balance insufficient")
                s.change(); s.ps = (s.ps * s.cs + k * v) / (s.cs + v); s.cs += v
            else:
                if v > s.cs: return no(2009, "position not enough")
                s.change(); s.w["fusdt"] += v * 1e-4 * (s.ps - k); s.cs -= v
            s.w["fusdt"] -= v * 1e-4 * k * s.ffee
        s.book[o["externalOid"]] = v; s.log.append((o["symbol"], side, v)); return dict(success=True, code=0, data=dict(orderId="1"))
    def move(s, q):
        k = q["asset"].lower(); n = float(q["amount"]); a, b = (k, "f" + k) if q["fromAccountType"] == "SPOT" else ("f" + k, k); assert {q["fromAccountType"], q["toAccountType"]} == {"SPOT", "FUTURES"}
        if n > (s.w[a] if a == k else s.state()["a" + k[0]]) + 1e-9: return 400, dict(code=10101, msg="Insufficient balance")
        s.change(); s.w[a] -= n; s.w[b] += n; s.log.append(("move", a, n)); return 200, [dict(tranId="1")]

class H(BaseHTTPRequestHandler):
    f = None
    def log_message(s, *a): pass
    def out(s, x, code=200): b = json.dumps(x).encode(); s.send_response(code); s.end_headers(); s.wfile.write(b)
    def do_GET(s): s.go("GET", "")
    def do_POST(s): s.go("POST", s.rfile.read(int(s.headers["Content-Length"] or 0)).decode())
    def act(s, go):
        """An order or transfer, which can be lost on the way there or on the way back."""
        f = H.f
        if f.drop: f.drop -= 1; return s.out({}, 504)
        c, r = go()
        if f.lose: f.lose -= 1; return s.out({}, 504)
        s.out(r, c)
    def go(s, m, body):
        f, u = H.f, urlparse(s.path); bid, ask = f.px(); ok = lambda d: s.out(dict(success=True, code=0, data=d)); no = lambda c, t: s.out(dict(success=False, code=c, message=t))
        if f.err: return s.out(f.err[1], f.err[0])
        if u.path.startswith("/api/v3/"):
            p = u.path[8:]
            if p == "ticker/bookTicker": return s.out(dict(symbol="BTCUSDT", bidPrice=f"{bid:.2f}", askPrice=f"{ask + .005:.2f}"))
            raw, sign = u.query.rsplit("&signature=", 1); q = {k: v[0] for k, v in parse_qs(raw).items()}
            if s.headers["X-MEXC-APIKEY"] != KEY: return s.out(dict(code=10072, msg="Api key info invalid"), 400)
            if hmac.new(SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest() != sign: return s.out(dict(code=700002, msg="Signature for this request is not valid."), 400)
            assert abs(f.clock.time() * 1000 - int(q["timestamp"])) < 2e4 and int(q["recvWindow"]) <= 60000
            if p == "account": x = f.shown(); return s.out(dict(canTrade=True, balances=[dict(asset="USDT", free=f"{x['usdt']:.8f}", locked="0"), dict(asset="BTC", free=f"{x['btc']:.8f}", locked="0"), dict(asset="MX", free="1", locked="0")]))
            if p == "order/test": return s.out({})
            if p == "order" and m == "POST": return s.act(lambda: (400, dict(code=f.refuse, msg="refused")) if f.refuse else f.spot(q))
            if p == "order":
                if f.blind or q["origClientOrderId"] not in f.book: f.blind = max(0, f.blind - 1); return s.out(dict(code=-2013, msg="Order does not exist."), 400)
                n = f.book[q["origClientOrderId"]]; return s.out(dict(symbol="BTCUSDT", executedQty=str(n), status="FILLED" if f.fill == 1 else "PARTIALLY_CANCELED"))
            if p == "capital/transfer": return s.act(lambda: f.move(q))
            return s.out({}, 404)
        p = u.path.replace("/api/v1/", "")
        if p.startswith("private/"):
            t = s.headers["Request-Time"]
            if s.headers["ApiKey"] != KEY or s.headers["Signature"] != hmac.new(SECRET.encode(), (KEY + t + (body or u.query)).encode(), hashlib.sha256).hexdigest(): return no(602, "signature")
            p = p[8:]
        sym = (parse_qs(u.query).get("symbol") or [""])[0]
        if p == "contract/ping": return ok(int(f.clock.time() * 1000))
        if p == "contract/detail": return ok(dict(symbol=sym, state=0, contractSize=100 if sym == "BTC_USD" else .0001, minVol=1, volUnit=1, priceUnit=.1, apiAllowed=True))
        if p == "contract/ticker": return ok(dict(symbol=sym, bid1=round(bid, 1), ask1=round(ask + .05, 1), fairPrice=f.price, lastPrice=f.price))
        if p == "contract/funding_rate/history": return ok(dict(resultList=[]))
        if p == "contract/kline/BTC_USDT":
            a, z = (int(parse_qs(u.query)[k][0]) for k in ("start", "end")); T = range(a, z + 1, 3600); return ok(dict(time=list(T), close=[f.days[min((t - a) // 86400, 49)] for t in T]))
        if p == "position/position_mode": return ok(f.mode)
        if p == "order/list/open_orders": return ok([])
        if p == "account/assets": x = f.shown(); return ok([dict(currency="USDT", equity=x["eu"], availableBalance=x["au"], unrealized=x["uu"]), dict(currency="BTC", equity=x["eb"], availableBalance=x["ab"], unrealized=x["ub"])])
        if p == "position/open_positions": x = f.shown(); return ok([dict(symbol=n, positionType=w, openType=2, state=1, holdVol=x[k]) for n, w, k in (("BTC_USD", 1, "ci"), ("BTC_USDT", 2, "cs")) if x[k]] + f.other)
        if p.startswith("order/external/"): v = f.book.get(p.split("/")[-1]); return ok(dict(state=3, dealVol=v)) if v is not None else no(2040, "order not exist")
        if p == "order/create": return s.act(lambda: (200, f.future(json.loads(body))))
        s.out({}, 404)

def page(price, own=True, half=False, short=False, extra=False, day="2029-10-04", votes=None): return dict(as_of=day, price=price, compass=dict(as_of=votes or day), position=dict(owns=own), trim=dict(now={"x": 1} if half else None), short=dict(now={"x": 1} if short else None), extra=dict(on=extra))
NOW = datetime(2029, 10, 5, 1, tzinfo=timezone.utc)       # in the only season the plan sells everything

class T(unittest.TestCase):
    @classmethod
    def setUpClass(c): c.v = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=c.v.serve_forever, daemon=True).start(); c.url = f"http://127.0.0.1:{c.v.server_port}"
    @classmethod
    def tearDownClass(c): c.v.shutdown()
    def setUp(s):
        s.keep = B.HERE, B.say, B.tell, B.time, L.time, B.where; B.HERE = tempfile.mkdtemp(); s.c = Clock(); s.told = []; B.say = lambda t: None; B.tell = s.told.append; B.time = L.time = s.c; B.where = lambda: "AU"; s.f = H.f = Fake(clock=s.c); s.ex = L.Real(KEY, SECRET, s.url); s.st = {}; s.now = NOW - timedelta(days=1)
    def tearDown(s): shutil.rmtree(B.HERE); B.HERE, B.say, B.tell, B.time, L.time, B.where = s.keep
    def go(s, version="long15", now=None, same=False, **k):
        if now is None:
            if not same: s.now += timedelta(days=1)
            now = s.now
        L.check(s.ex, s.st, now, lambda: B.write("state.json", s.st), version, None, lambda: page(s.f.price, day=(now - timedelta(days=1)).strftime("%Y-%m-%d"), **k))
    def share(s): x = s.f.state(); return (x["btc"] + x["eb"]) * s.f.price / s.f.total(), x["ci"] * 100 / s.f.total(), x["cs"] * 1e-4 * s.f.price / s.f.total()
    def test_a_whole_cycle(s):
        s.go(); s.assertGreater(s.share()[0], .994); n = len(s.f.log); s.go(); s.assertEqual(len(s.f.log), n); s.assertEqual((s.f.ci, s.f.cs), (0, 0))      # the same answer twice does nothing
        s.go(extra=True); s.assertEqual(s.f.ci, 4); s.assertGreater(s.f.w["fbtc"], .0198); s.f.price = 60000.0; s.go(extra=True); s.assertEqual(s.f.ci, 4); before = s.f.total()      # half of $999, in $100 steps, and never resized
        s.go(); s.assertEqual(s.f.ci, 0); s.assertAlmostEqual(s.f.total(), before, delta=1); s.assertAlmostEqual(s.f.total(), 1000 * 1.2 + 400 * .2, delta=3)      # the extra earned its share
        s.go(half=True); s.assertAlmostEqual(s.share()[0], .5, delta=.005); s.f.price = 50000.0; s.go(half=True); s.go(); s.assertGreater(s.share()[0], .994)
        s.go(own=False); s.assertLess(s.share()[0], .005); s.assertEqual(s.f.w["fbtc"] < 1e-4, True); s.go(own=False, short=True); s.assertAlmostEqual(s.share()[2], .25, delta=.01); v = s.f.total(); s.f.price = 25000.0; s.assertAlmostEqual(s.f.total() / v, 1.125, delta=.003)
        s.go(own=False, short=True); s.go(); s.assertEqual(s.f.cs, 0); s.assertGreater(s.share()[0], .994); s.assertLess(s.f.w["fusdt"], 1.01)      # the next cycle: the short is closed and everything is Bitcoin again
    def test_the_normal_version_never_borrows(s):
        s.go("long", extra=True); s.assertGreater(s.share()[0], .994); s.assertFalse([x for x in s.f.log if x[0] in ("BTC_USD", "BTC_USDT", "move")])
    def test_it_does_not_join_an_extra_or_a_short_halfway(s):
        s.go(extra=True); s.assertEqual(s.f.ci, 0); s.go(extra=True); s.assertEqual(s.f.ci, 0); s.go(); s.go(extra=True); s.assertEqual(s.f.ci, 4); s.f = H.f = Fake(clock=s.c); s.st = {}; s.go(own=False, short=True); s.assertEqual((s.f.cs, s.f.log), (0, []))
    def test_new_money_is_invested_while_it_holds(s):
        s.go(); s.f.w["usdt"] += 500; s.go(); s.assertGreater(s.share()[0], .994); s.go(half=True); c = s.f.w["usdt"]; s.f.w["usdt"] += 300; s.go(half=True); s.assertAlmostEqual(s.f.w["usdt"], c + 300, places=3)      # with half sold, new money waits too
        s.go(own=False); s.f.w["usdt"] += 100; n = len(s.f.log); s.go(own=False); s.assertEqual(len(s.f.log), n)
    def test_partly_filled_lost_and_slow(s):
        for kw in (dict(fill=.6), dict(lose=1), dict(drop=1), dict(lag=9), dict(blind=60), dict(lag=5, lose=2), dict(fill=.5, lag=4)):
            with s.subTest(kw):
                s.f = H.f = Fake(clock=s.c); s.st = {}; s.f.__dict__.update(kw)
                for w in (dict(), dict(extra=True), dict(half=True), dict(own=False), dict(own=False, short=True), dict()):
                    for _ in range(12):
                        try: s.go(**w)
                        except B.Stop: s.c.sleep(130); continue
                        if not s.st["pending"]: break
                    x = s.share(); s.assertFalse(s.st["pending"], (kw, w)); s.assertAlmostEqual(x[0], 0 if w.get("own") is False else .5 if w.get("half") else 1, delta=.012); s.assertEqual(bool(s.f.ci), bool(w.get("extra"))); s.assertLessEqual(x[1], .505); s.assertEqual(bool(s.f.cs), bool(w.get("short"))); s.assertLess(x[2], .256)
    def alarm(s, words, **k):
        """It looks again for 25 minutes before it raises the alarm."""
        n = len(s.f.log); s.assertRaisesRegex(B.Stop, "looks again", s.go, **k); s.c.sleep(1600); s.assertRaisesRegex(B.Halt, words, s.go, same=True, **k); s.assertEqual(len(s.f.log), n)
    def test_things_a_person_must_look_at(s):
        s.go(); s.go(extra=True); s.f.ci = 0; s.alarm("by hand or liquidated", extra=True)
        s.f = H.f = Fake(clock=s.c); s.st = {}; s.go(); s.f.w["btc"] /= 2; s.alarm("left the account"); s.f = H.f = Fake(clock=s.c); s.st = {}; s.go(); s.go(extra=True); s.f.w["fbtc"] *= .9; s.alarm("left the account", extra=True)
        s.f = H.f = Fake(clock=s.c); s.st = {}; s.f.other = [dict(symbol="ETH_USDT", positionType=1, openType=2, state=1, holdVol=1)]; s.assertRaisesRegex(B.Halt, "another trade", s.go)
        s.f = H.f = Fake(usdt=30, clock=s.c); s.st = {}; s.assertRaisesRegex(B.Halt, "needs", s.go, "long"); s.f = H.f = Fake(clock=s.c); s.st = {}; s.go("long"); s.assertRaisesRegex(B.Halt, "version", s.go, "long15")
    def test_bad_pages_change_nothing(s):
        s.go(); n = len(s.f.log); P = page(50000.0); bad = [dict(P, as_of="2029-10-03"), dict(P, compass=dict(as_of="2029-10-02")), dict(P, position=dict(owns=None)), dict(P, position={}), {}, [], dict(P, price=0)]
        for x in bad:
            with s.assertRaises(B.Stop): L.check(s.ex, s.st, NOW, lambda: None, "long15", None, lambda: x)
        s.assertEqual(len(s.f.log), n)
    def test_refusals_and_a_wrong_secret(s):
        s.f.refuse = 10101; s.assertRaisesRegex(B.Stop, "not enough money", s.go); s.assertIsNone(s.st["last"]); s.f.refuse = None; s.go(); s.assertGreater(s.share()[0], .994); s.ex.secret = "x"; s.assertRaisesRegex(B.Refused, "secret key", s.go); s.ex.secret = SECRET
        s.f.err = (429, dict(code=429, msg="Too Many Requests")); s.assertRaises(B.Stop, s.go); s.f.err = (503, {}); s.assertRaises(B.Stop, s.go); s.f.err = (403, {}); s.assertRaises(B.Halt, s.go)
    def test_the_emergency_exit_only_takes_the_extra_off(s):
        s.go(); s.go(extra=True); s.now += timedelta(days=1); NOW_ = s.now; late = NOW_.replace(hour=7); dead = lambda: (_ for _ in ()).throw(B.Stop("down")); run = lambda t: L.check(s.ex, s.st, t, lambda: None, "long15", None, dead); s.f.days = [50000.0] * 50
        s.assertRaises(B.Stop, run, late); s.f.days = [50000.0] * 49 + [48000.0]; s.assertRaises(B.Stop, run, NOW_); s.assertEqual(s.f.ci, 4); run(late); s.assertEqual(s.f.ci, 0); s.assertGreater(s.share()[0], .994); s.assertIn("Emergency exit", s.told[-1])
        s.go(extra=True); s.assertEqual(s.f.ci, 0); s.go(); s.go(extra=True); s.assertEqual(s.f.ci, 4)
    def test_the_order_test_and_pretend_money(s):
        for v in L.NAMES: s.f = H.f = Fake(clock=s.c); s.ex = L.Real(KEY, SECRET, s.url); c = L.order_test(s.ex, v); s.assertTrue(0 < c < 1, c); s.assertAlmostEqual(s.f.total(), 1000 - c, delta=.02); s.assertEqual((s.f.ci, s.f.cs), (0, 0)); s.assertGreater(s.f.w["usdt"], 994)
        ex = s.ex = L.Pretend(1000, s.url); s.st = {}
        for w in (dict(), dict(extra=True), dict(half=True), dict(own=False), dict(own=False, short=True), dict()): s.go(**w); s.assertFalse(s.st["pending"])
        A = ex.look(); s.assertAlmostEqual(L.usd(A, 50000), 1000, delta=8); s.assertEqual((A["ci"], A["cs"]), (0, 0)); s.assertFalse(any(v < -1e-9 for v in A.values()))
    def test_the_daily_message(s):
        out = []; keep = B.phone; B.phone = lambda t, *a, **k: out.append(t) or True; B.write("settings.json", dict(L.SETTINGS, phone_alerts="x", version="long15"))
        try:
            s.go(now=NOW); L.report(s.st, now=NOW); L.report(s.st, now=NOW); s.assertEqual(out, ["Daily check. Done: it is now all in Bitcoin, and the account shows it."]); d = NOW + timedelta(days=1); s.go(now=d); L.report(s.st, now=d); s.assertIn("Nothing to do: it stays all in Bitcoin", out[-1]); d += timedelta(days=1)
            L.report(s.st, "late", now=d); s.assertEqual(len(out), 2); L.report(s.st, "late", now=d.replace(hour=5)); s.assertIn("nothing was done yet: late", out[-1]); s.st["pending"] = True; L.report(s.st, "no", now=d + timedelta(days=1)); s.assertIn("wants to change", out[-1]); s.assertFalse([x for x in out if "$" in x])
        finally: B.phone = keep
    def test_commands(s):
        api, get, asked = B.API, L.signal, B.ask; os.environ.pop("MEXC_KEY", None); B.API = s.url; L.Real.__init__.__defaults__ = L.Pretend.__init__.__defaults__ = B.Market.__init__.__defaults__ = B.Real.__init__.__defaults__ = (s.url,); L.signal = lambda now, v, g=None: get(now, v, lambda: page(s.f.price, day=(now - timedelta(days=1)).strftime("%Y-%m-%d"))); said = []; B.say = said.append; s.f.days = [50000.0] * 50; import builtins; ask = builtins.input
        try:
            B.write("settings.json", dict(L.SETTINGS, version="long15", real_money="yes", country_i_am_in="Australia", start_money=1000)); B.write("keys.json", dict(key=KEY, secret=SECRET)); s.assertTrue(L.checklist(), said); s.assertEqual(s.f.log, [])
            builtins.input = lambda q="": "TEST"; s.assertTrue(L.main("test")); s.assertTrue(L.once()); s.assertGreater(s.share()[0], .99); s.assertIn("REAL account", said[-1]); L.main("status"); s.assertIn("REAL", said[-1]); s.assertRaises(B.Halt, L.main, "test"); L.setup.__globals__["B"].ask = lambda q, *a, **k: "no"; L.main("setup"); s.assertEqual(L.settings()["real_money"], "yes")
            builtins.input = lambda q="": "no"; n = len(s.f.log); L.main("close"); s.assertEqual(len(s.f.log), n); builtins.input = lambda q="": "CLOSE"; L.main("close"); s.assertLess(s.share()[0], .005); n = len(s.f.log); L.main("run"); s.assertEqual(len(s.f.log), n); L.main("resume"); L.main("run"); s.assertGreater(s.share()[0], .99)
            c = L.settings(); c["country_i_am_in"] = "Canada"; B.write("settings.json", c); s.assertRaises(B.Halt, L.account)
        finally: B.ask = asked; B.API, L.signal, builtins.input = api, get, ask; L.Real.__init__.__defaults__ = L.Pretend.__init__.__defaults__ = B.Market.__init__.__defaults__ = B.Real.__init__.__defaults__ = (api,)
    def test_one_old_or_empty_answer(s):
        """After every order and transfer, one reading at a time is old or empty. Nothing may be bought twice, sold twice, or called done when it is not."""
        real = s.ex.look; q = []; past = []
        def look():
            A = real(); past.append(A); x = q.pop(0) if q else None; return A if x is None else dict.fromkeys(A, 0.0) if x == 0 or len(past) < 3 else past[-x]
        s.ex.look = look
        for kind in (0, 2, 3, 5):
            for at in range(0, 24):
                s.f = H.f = Fake(clock=s.c); s.st = {}; s.now = NOW; past.clear(); q[:] = []; s.go()
                for w in (dict(extra=True), dict(half=True), dict(), dict(own=False), dict(own=False, short=True), dict()):
                    q[:] = [None] * at + [kind]
                    for _ in range(6):
                        try: s.go(**w, same=_ > 0)
                        except B.Stop: s.c.sleep(130); continue
                        if not s.st["pending"]: break
                    x = s.share(); s.assertFalse(s.st["pending"]); s.assertAlmostEqual(x[0], 0 if w.get("own") is False else .5 if w.get("half") else 1, delta=.012, msg=(kind, at, w)); s.assertLess(x[1], .43); s.assertEqual(bool(s.f.ci), bool(w.get("extra"))); s.assertLess(x[2], .256); s.assertEqual(bool(s.f.cs), bool(w.get("short")))
    def test_empty_answers_never_count_as_closed(s):
        real = s.ex.look
        for k in (1, 2, 3, 4, 6, 9):
            s.f = H.f = Fake(clock=s.c); s.st = {}; s.now = NOW; s.ex.look = real; s.go(); s.go(extra=True); q = [0] * k; s.ex.look = lambda: (dict.fromkeys(real(), 0.0) if q.pop() == 0 else None) if q else real()
            for _ in range(8):
                try: L.finish_close(s.ex, s.st, lambda: None); break
                except B.Stop: s.assertGreater(s.share()[0] + s.f.ci, .4, k); s.c.sleep(130)
            s.assertLess(s.share()[0], .005, k); s.assertEqual(s.f.ci, 0, k)
    def test_a_borrowed_part_that_waited_is_worked_out_again(s):
        s.go(); ok = s.ex.contract_order; s.ex.contract_order = lambda *a: (_ for _ in ()).throw(B.Refused("2005: no")); s.assertRaises(B.Stop, s.go, extra=True); a = s.st["more"]; s.assertEqual(s.f.ci, 0); s.ex.contract_order = ok; s.f.price *= 1.24; s.go(extra=True); s.assertGreater(s.f.ci, a); s.assertAlmostEqual(s.share()[1], .5, delta=.1)
    def test_a_live_purchase_is_never_sent_again(s):
        s.go(); sent = []; ok = s.ex.contract_order; pr = s.ex.fut.private; s.ex.contract_order = lambda *a: sent.append(a); s.ex.fut.private = lambda m, p, x=None: dict(state=2, dealVol=0) if p.startswith("order/external") else pr(m, p, x)
        s.assertRaises(B.Stop, s.go, extra=True); s.c.sleep(700); s.assertRaises(B.Stop, s.go, extra=True, same=True); s.assertEqual(len(sent), 1)
        s.ex.contract_order = ok; s.ex.fut.private = pr; s.go(extra=True, same=True); s.assertGreater(s.f.ci, 0); s.ex.contract_order = lambda *a: sent.append(a); s.ex.fut.private = lambda m, p, x=None: dict(state=2, dealVol=0) if p.startswith("order/external") and not s.f.book.get(p.split("/")[-1]) else pr(m, p, x)
        s.assertRaises(B.Stop, s.go); s.c.sleep(700); s.ex.contract_order = ok; s.go(same=True); s.assertEqual(s.f.ci, 0)      # the way out is never held up
    def test_a_close_that_does_not_finish_is_never_undone(s):
        api, get, ask = B.API, L.signal, __builtins__["input"] if isinstance(__builtins__, dict) else __builtins__.input; import builtins; said = []; B.say = said.append; both = (L.Real, L.Pretend, B.Market, B.Real)
        for x in both: x.__init__.__defaults__ = (s.url,)
        L.signal = lambda now, v, g=None: get(now, v, lambda: page(s.f.price, day=(now - timedelta(days=1)).strftime("%Y-%m-%d"))); builtins.input = lambda q="": "CLOSE"
        try:
            B.write("settings.json", dict(L.SETTINGS, version="long15", real_money="yes", country_i_am_in="Australia")); B.write("keys.json", dict(key=KEY, secret=SECRET)); L.once(); s.assertGreater(s.share()[0], .99); s.f.refuse = 700007; L.main("close"); s.assertIn("NOT CLOSED YET", said[-1]); L.once(); s.assertGreater(s.share()[0], .99)
            s.f.refuse = None; L.once(); s.assertLess(s.share()[0], .005); s.assertIn("Everything is in cash", s.told[-1]); n = len(s.f.log); L.once(); L.once(); s.assertEqual(len(s.f.log), n); L.main("resume"); L.once(); s.assertGreater(s.share()[0], .99)
        finally:
            L.signal, builtins.input = get, ask
            for x in both: x.__init__.__defaults__ = (api,)
    def test_finished_while_the_page_is_down(s):
        dead = lambda: (_ for _ in ()).throw(B.Stop("down")); late = lambda d=1: s.now + timedelta(days=d, hours=7); down = lambda t: s.assertRaises(B.Stop, L.check, s.ex, s.st, t, lambda: None, "long15", None, dead)
        s.go(); s.go(extra=True); s.f.refuse = 10101; ok = s.ex.contract_order; s.ex.contract_order = lambda *a: (_ for _ in ()).throw(B.Stop("busy")); s.f.days = [50000.0] * 49 + [48000.0]
        try: L.check(s.ex, s.st, late(), lambda: None, "long15", None, dead)
        except B.Stop: pass
        s.assertEqual(s.f.ci, 4); s.ex.contract_order = ok; s.f.refuse = None; s.c.sleep(700); down(late(2)); s.assertEqual(s.f.ci, 0); s.assertGreater(s.share()[0], .99)
        s.go(); s.f.refuse = 10101; s.assertRaises(B.Stop, s.go, own=False); s.f.refuse = None; down(late(3)); s.assertLess(s.share()[0], .005)      # selling everything is finished too
        s.go(own=False); s.f.refuse = 10101; s.assertRaises(B.Stop, s.go); s.f.refuse = None; down(late(3)); s.assertLess(s.share()[0], .005); s.go(); s.assertGreater(s.share()[0], .99)      # an old decision to buy waits for the page
    def test_the_short_ends_without_the_page(s):
        dead = lambda: (_ for _ in ()).throw(B.Stop("down")); s.go(own=False); s.go(own=False, short=True); s.assertGreater(s.f.cs, 0); late = s.now + timedelta(days=1, hours=7); s.f.days = [50000.0] * 49 + [59000.0]; s.assertRaises(B.Stop, L.check, s.ex, s.st, late, lambda: None, "long15", None, dead); s.assertGreater(s.f.cs, 0)
        s.f.days[-1] = 60100.0; L.check(s.ex, s.st, late, lambda: None, "long15", None, dead); s.assertEqual(s.f.cs, 0)
    def test_one_decision_a_day_and_no_strange_sale(s):
        s.go(); s.go(extra=True); n = len(s.f.log)
        for w in (dict(half=True), dict(own=False), dict(), dict(extra=True), dict(half=True)): s.go(same=True, **w)
        s.assertEqual(s.f.ci, 0); s.assertGreater(s.share()[0], .99); s.assertLessEqual(len(s.f.log), n + 2)
        s.now = datetime(2028, 3, 1, 1, tzinfo=timezone.utc); s.go(); s.go(own=False); s.assertGreater(s.share()[0], .99); s.assertIn("second day", s.told[-1]); s.go(); s.go(own=False); s.assertGreater(s.share()[0], .99); s.go(own=False); s.assertLess(s.share()[0], .005)
    def test_a_crash_never_blocks_the_way_out(s):
        far = lambda **k: L.check(s.ex, s.st, s.now, lambda: None, "long15", None, lambda: dict(page(50000.0, day=(s.now - timedelta(days=1)).strftime("%Y-%m-%d"), **k)))
        s.go(); s.go(extra=True); s.f.price = 35000.0; s.now += timedelta(days=1); far(); s.assertEqual(s.f.ci, 0); s.now += timedelta(days=1); s.assertRaisesRegex(B.Stop, "25%", far, extra=True); s.now += timedelta(days=1); far(own=False); s.assertLess(s.share()[0], .005); s.now += timedelta(days=1); s.assertRaisesRegex(B.Stop, "25%", far)
    def test_a_jump_never_blocks_the_end_of_the_short(s):
        s.go(own=False); s.go(own=False, short=True); s.assertGreater(s.f.cs, 0); p = s.f.price; s.f.price = p * 1.3; s.now += timedelta(days=1); L.check(s.ex, s.st, s.now, lambda: None, "long15", None, lambda: page(p, day=(s.now - timedelta(days=1)).strftime("%Y-%m-%d"))); s.assertEqual(s.f.cs, 0); s.assertLess(s.share()[0], .01); s.go(); s.assertGreater(s.share()[0], .98)
        s.go(own=False); s.go(own=False, short=True); p = s.f.price; s.f.price = p * 1.3; s.now += timedelta(days=1); s.f.drop = 1; pg = lambda: page(p, day=(s.now - timedelta(days=1)).strftime("%Y-%m-%d")); again = lambda: L.check(s.ex, s.st, s.now, lambda: None, "long15", None, pg)
        s.assertRaises(B.Stop, again); s.assertGreater(s.f.cs, 0); s.c.sleep(900); s.assertRaises(B.Stop, again); s.assertEqual(s.f.cs, 0); s.assertLess(s.share()[0], .01)
    def test_a_strange_sale_lets_the_extra_go(s):
        s.now = datetime(2028, 3, 1, 1, tzinfo=timezone.utc); s.go(); s.go(extra=True); s.assertEqual(s.f.ci, 4); s.go(own=False); s.assertEqual(s.f.ci, 0); s.assertGreater(s.share()[0], .98)
    def test_filled_but_not_shown_is_never_sent_twice(s):
        """MEXC says the order was filled, while the list of open trades is still the old one."""
        for w, key in ((dict(extra=True), "ci"), (dict(own=False, short=True), "cs")):
            for wait in (200, 1100, 5000):
                s.f = H.f = Fake(clock=s.c); s.st = {}; s.now = NOW; s.go(); s.go(own=False) if key == "cs" else None; real, shown, hide = s.f.future, s.f.shown, [0]; s.told.clear()
                def future(o): hide[0] = hide[0] or s.c.t + wait; return real(o)
                s.f.future = future; s.f.shown = lambda: (lambda x: dict(x, **{key: 0}) if s.c.t < hide[0] else x)(shown()); halted = False
                for i in range(8):
                    try: s.go(same=i > 0, **w); break
                    except B.Stop: s.c.sleep(600)
                    except B.Halt: halted = True; break
                x = s.share(); s.assertLess(x[1], .45); s.assertLess(x[2], .26); s.assertEqual(halted, wait == 5000, (w, wait)); s.assertEqual(sum(q[0] in ("BTC_USD", "BTC_USDT") for q in s.f.log), 1)
    def test_too_much_is_cut(s):
        s.go(); s.go(extra=True); s.st["seen"]["ci"] = s.f.ci = 8; s.st["pending"] = True; s.go(extra=True); s.assertEqual(s.f.ci, 4)
    def test_one_wallet_a_moment_behind(s):
        """One reading with one new and one old wallet counts the same money twice. It may never stop the bot."""
        real = L.Real.look
        try:
            for w in (dict(half=True), dict(own=False), dict(own=False, short=True)):
                for at in range(2, 40, 3):
                    for keys in (("fusdt", "fbtc", "free_usdt", "free_btc", "open_btc", "open_usdt"), ("usdt", "btc")):
                        s.f = H.f = Fake(clock=s.c); s.st = {}; s.now = NOW; s.go(); s.go(own=False) if w.get("short") else s.go(extra=True); past = []
                        def look(x):
                            A = real(x); past.append(A); return dict(A, **{k: past[-3][k] for k in keys}) if len(past) == at and at > 2 else A
                        L.Real.look = look
                        for i in range(10):
                            try: s.go(same=i > 0, **w); break
                            except B.Stop: s.c.sleep(900)
                        L.Real.look = real; s.assertFalse(s.st["pending"]); s.go(**w); x = s.share(); s.assertAlmostEqual(x[0], .5 if w.get("half") else 0, delta=.02); s.assertEqual((bool(s.f.ci), bool(s.f.cs)), (False, bool(w.get("short")))); s.assertLess(x[2], .27)
        finally: L.Real.look = real
    def test_a_lost_buy_never_blocks_the_emergency_exit(s):
        s.go(); s.go(extra=True); s.f.w["usdt"] += 500; s.f.drop = 1; s.assertRaises(B.Stop, s.go, extra=True); s.f.days = [50000.0] * 49 + [40000.0]; s.c.sleep(900)
        dead = lambda: (_ for _ in ()).throw(B.Stop("down")); L.check(s.ex, s.st, s.now + timedelta(days=1, hours=7), lambda: None, "long15", None, dead); s.assertEqual(s.f.ci, 0); s.assertGreater(s.share()[0], .98)
    def test_resume(s):
        api, get = B.API, L.account; L.account = lambda: (s.ex, "state.json", 1000.0, "long15"); save = lambda: B.write("state.json", s.st); back = lambda: (save(), L.main("resume"), setattr(s, "st", B.read("state.json")))
        try:
            s.go(extra=True); s.f.w["btc"] *= .9; s.alarm("left", extra=True); s.st["halted"] = "x"; back(); s.go(extra=True); s.assertEqual(s.f.ci, 0); s.go(); s.go(extra=True); s.assertGreater(s.f.ci, 0)      # an extra it never joined is still not joined
            s.f.w["fbtc"] *= .9; s.alarm("left", extra=True); n = s.f.ci; back(); s.go(extra=True); s.assertEqual(s.f.ci, n)                      # its own extra goes on
            s.go(half=True); s.f.w["btc"] *= .8; s.f.w["fbtc"] *= .8; s.alarm("left", half=True); k = s.f.w["btc"] + s.f.w["fbtc"]; back(); s.go(half=True); s.assertAlmostEqual(s.f.w["btc"] + s.f.w["fbtc"], k, places=4)      # what was taken out is not bought back
        finally: L.account = get
    def test_a_first_start_with_half_sold(s):
        s.f.w["btc"] = .01; s.f.w["usdt"] = 500.0; s.go(half=True); s.assertEqual(s.f.log, []); s.f = H.f = Fake(clock=s.c); s.f.w["btc"] = .00014; s.st = {}; s.go(half=True); s.assertAlmostEqual(s.share()[0], .5, delta=.01)
    def test_every_past_cycle_lands_on_the_plan(s):
        """Each change the plan ever made since 2011, sent through the bot at the closing prices, against the plan's own curves."""
        from engine import plan, validate as V
        import pandas as pd
        c, votes, up, *_ = plan.load(); own, *_ = plan.simulate(c, votes, up); full = V.load().close; sh, cur, *_ = plan.simulate_short(c, own, full.rolling(plan.SHORT_AVERAGE).mean()); tm, hf, *_ = plan.simulate_trim(c, own, full, plan.heat(full).reindex(c.index).hot); sh += [cur] if cur else []; tm += [hf] if hf else []
        n = len(c); HF, S, off = (np.zeros(n, bool) for _ in range(3))
        for q in tm: HF[q["i"]:q.get("end", n)] = True
        for q in sh: S[q["i"]:q.get("end", n)] = True
        base = plan.curve(c, own) * plan.short_factor(c, sh).cumprod() * plan.trim_factor(c, tm).cumprod(); held, _ = plan.simulate_extra(c, own, HF, full.rolling(plan.EXTRA_AVERAGE).mean()); O = own.values > 0
        for v, curve in (("long", base), ("long15", plan.extra_growth(c, base, held))):
            s.f = H.f = Fake(usdt=1e6, price=float(c.iloc[0]), clock=s.c); s.f.fee = V.COST; s.f.ffee = V.COST; s.f.spread = 1e-7; s.ex = L.Real(KEY, SECRET, s.url); s.st = {}; last = None; worst = 0.0; z = None; keep = L.signal
            a = c.index.get_loc(pd.Timestamp("2014-10-01")); b0 = None                                       # before that a $100 contract and a cent are too coarse for these prices
            for i in range(a, n):
                w = dict(own=bool(O[i]), half=bool(HF[i]), short=bool(S[i] and not O[i]), extra=bool(held[i] and v == "long15")); s.f.price = float(c.iloc[i])
                if s.f.ci: s.f.w["fbtc"] -= s.f.ci * 100 / s.f.price * plan.EXTRA_YEARLY_COST / 365.25
                if s.f.cs: s.f.w["fusdt"] -= s.f.cs * 1e-4 * s.f.price * plan.SHORT_YEARLY_COST / 365.25
                if w != last:
                    if s.st: s.st["seen"] = None                                                        # weeks of funding at once, which a daily check never sees
                    t = (c.index[i] + pd.Timedelta(days=1, hours=1)).to_pydatetime().replace(tzinfo=timezone.utc); s.go(v, now=t, **w); last = w; s.assertFalse(s.st["pending"])
                if b0 is None: b0 = s.f.total() / float(curve.iloc[i]); continue
                worst = max(worst, abs(s.f.total() / float(curve.iloc[i]) / b0 - 1))
            print(v, "largest gap to the plan's own curve", round(worst * 100, 1), "%, end", round((s.f.total() / float(curve.iloc[-1]) / b0 - 1) * 100, 1), "%, orders", len(s.f.log)); s.assertLess(worst, .06 if v == "long15" else .03)

if __name__ == "__main__": unittest.main()

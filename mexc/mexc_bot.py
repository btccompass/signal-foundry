"""Follows the Signal Foundry "3x risk" level on MEXC's Bitcoin futures (BTC_USDT).

It starts with PRETEND money. It uses MEXC's real prices, fees and funding, but sends no orders.

  python mexc_bot.py setup      answer a few questions and you are ready
  python mexc_bot.py            check once, and trade (pretend) if the answer changed
  python mexc_bot.py loop       keep running, and check every 15 minutes
  python mexc_bot.py status     show what it holds
  python mexc_bot.py keys       type in your MEXC keys. They stay on this computer
  python mexc_bot.py check      test the keys and the account. It never trades
  python mexc_bot.py test       REAL: buy and sell the smallest amount, about $5, to prove the account works
  python mexc_bot.py rehearse   REAL: a whole trade in a minute or two, at full size: open at 4x, cut twice, turn to a short, cut, close
  python mexc_bot.py resume     go on after it stopped and you have looked
  python mexc_bot.py close      close the trade now and stop

A file called STOP in the same folder stops all trading until you delete it.
The page decides which way and how big. This file only makes the account match it. Needs Python 3.9 or newer and nothing else.
"""
import csv, hashlib, hmac, json, math, os, secrets, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SIGNAL = "https://btccompass.github.io/signal-foundry/data/main.json"
API, SYMBOL = "https://api.mexc.com", "BTC_USDT"
TIMES, MOST = 3, 4.0                    # the page's "3x risk" level: trades 3 times normal, never more than 4 times the money
LEVERAGE = 5                            # the setting MEXC asks for. The trade itself never opens above MOST
FEE = .0008                             # MEXC's fee for an instant order sent by a program, checked 28 December 2026
TEST = 6.0                              # dollars in each order of the small real test
REACH = .003                            # an order never pays more than 0.3% past the best price
LATE = 6                                # hours without a usable answer before the phone is told, and before the emergency exit may act
SILENT, BEAT = "3h", 1800               # the phone is told this long after the computer's last sign of life, which is sent every BEAT seconds
NEAR = .005                             # the emergency exit needs the price at least 0.5% past its average
BARRED = ("canada", "united states", "usa", "us", "united kingdom", "uk", "france", "netherlands", "hong kong", "singapore", "china", "malaysia", "kazakhstan", "russia", "belarus", "north korea", "cuba", "iran", "sudan")
BARRED_CODES = "CA US GB FR NL HK SG CN MY KZ RU BY KP CU IR SD".split()
DEFAULTS = {"real_money": "no", "country_i_am_in": "", "start_money": 1000, "phone_alerts": ""}
path = lambda n: os.path.join(HERE, n)

class Stop(Exception):
    """A reason not to trade in this run. The next run tries again."""
class Halt(Exception):
    """Something a person has to look at. Nothing is traded until they do."""
class Refused(Exception):
    """MEXC answered no."""

LABEL = ""                              # "Rehearsal: " in front of every message and record while one runs
def say(t):
    try: print(f"{datetime.now():%d %b %H:%M}  {t}", flush=True)
    except OSError: pass                 # the window was closed. That must never stop a trade halfway
PHONE = "https://ntfy.sh"
def phone(t, end="", method="POST", **headers):
    """One message to the phone, if that was set up. True when it was sent."""
    c = read("settings.json") or {}; topic = str(c.get("phone_alerts") or "")
    if not topic: return False
    if t: t = LABEL + t
    if t and str(c.get("real_money")).lower() != "yes": t = f"(Pretend money) {t}"
    try: urllib.request.urlopen(urllib.request.Request(f"{PHONE}/{urllib.parse.quote(topic)}{end}", data=t.encode() if t else None, method=method, headers={"Title": str((read("settings.json") or {}).get("name") or "Deltron Swing"), **headers}), timeout=10).close(); return True
    except Exception as e: say(f"(the phone message could not be sent: {str(e)[:60]})"); return False
def tell(t):
    """Says it, and sends it to the phone if that was set up. Never an amount of money, because the message goes through a free public service."""
    say(t); phone(t)
def quiet_id(): return "/still-running" + "".join(c for c in str((read("settings.json") or {}).get("version") or "") if c.isalnum())     # every bot has its own warning, so one that runs cannot hide one that does not
def part_time():
    """True on a home computer that is only on for a few hours a day."""
    return str((read("settings.json") or {}).get("computer_is_on") or "").lower().startswith("part")
def alive(last):
    """Leaves a warning with the message service that goes out in 3 hours, and pushes it back every half hour. If this computer goes silent, nothing pushes it back."""
    if time.time() - last < BEAT: return last
    if part_time(): return time.time() if phone("The computer has not been on for a day. Please turn it on, so today's decision can be made.", quiet_id(), In="25h") else last
    return time.time() if phone("The computer has been silent for 3 hours. It may be off, asleep or offline. An open trade is not being watched.", quiet_id(), In=SILENT) else last
def trouble(why, now=None):
    """A check that did not work. The phone is told after LATE hours without a good one, and then once a day."""
    t = time.time() if now is None else now; a = read("alive.json", {}); a.setdefault("ok", t)
    if t - a["ok"] >= (30 if part_time() else LATE) * 3600 and t - a.get("told", 0) >= 86400: a["told"] = t; tell(f"No working check for {(t - a['ok']) / 3600:.0f} hours: {why}. It keeps trying.")
    write("alive.json", a)
def fine(now=None):
    a = read("alive.json", {}); write("alive.json", {"ok": time.time() if now is None else now})
    if a.get("told"): tell("Working again.")
def read(n, other=None):
    if not os.path.exists(path(n)): return other
    with open(path(n), encoding="utf-8") as f: return json.load(f)
def write(n, x):
    with open(path(n) + ".tmp", "w", encoding="utf-8") as f: json.dump(x, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(path(n) + ".tmp", path(n))

def where():
    """The country this computer's internet address belongs to, such as AU. Empty when it cannot be told."""
    try:
        with urllib.request.urlopen(urllib.request.Request("https://www.cloudflare.com/cdn-cgi/trace", headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r: return next((x[4:].strip() for x in r.read().decode().splitlines() if x.startswith("loc=")), "")
    except Exception: return ""
_place = [0.0, ""]
def place():
    if time.time() - _place[0] > 21600: _place[:] = [time.time(), where()]
    return _place[1]

# ---------- MEXC ----------
def http(method, url, headers=None, body=None, timeout=15):
    q = urllib.request.Request(url, data=body.encode() if body else None, method=method, headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(q, timeout=timeout) as r: return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        t = e.read().decode(errors="replace")[:300]
        if 400 <= e.code < 500:                              # MEXC puts some of its own answers in an error page. Those are read like any other answer
            try: j = json.loads(t)
            except ValueError: j = None
            if isinstance(j, dict) and j.get("success") is False and j.get("code"): return j
        if e.code in (403, 451): raise Halt(f"MEXC refused the connection ({e.code}). It does this in countries it does not serve. {t}")
        raise Stop(f"the server answered {e.code}: {t}")
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError, OSError) as e:
        if "CERTIFICATE_VERIFY" in str(e): raise Stop("Python cannot check security certificates. On a Mac, open the Python folder in Applications and run Install Certificates")
        raise Stop(f"no usable answer from {urllib.parse.urlparse(url).netloc}: {str(e)[:80]}")

PLAIN = {401: "MEXC does not know this key", 402: "the key is wrong or has expired", 406: "the key is linked to another internet address than this computer's", 602: "the secret key is wrong", 2005: "not enough money in the futures wallet", 6001: "MEXC has restricted trading on this account", 6002: "MEXC has restricted trading on this account"} | {k: "the key may not do this. It needs reading and orders for futures" for k in (511, 701, 702, 703, 704)}
BUSY = (500, 501, 506, 510, 603, 604, 801)                  # MEXC is busy or closed for a moment: not a no, so the next check looks again
def good(j):
    if isinstance(j, dict) and not j.get("success") and j.get("code") in BUSY: raise Stop(f"MEXC is busy ({j['code']}: {j.get('message')})")
    if isinstance(j, dict) and not j.get("success") and j.get("code") in PLAIN: raise Refused(f"{j['code']}: {PLAIN[j['code']]}")
    if not isinstance(j, dict) or not j.get("success"): raise Refused(f"{(j or {}).get('code')}: {(j or {}).get('message') or (j or {}).get('msg') or 'no reason given'}")
    return j.get("data")

PAUSE = 4                               # seconds between tries when MEXC is busy
def reading(f):
    """A question to MEXC that changes nothing, asked again twice if it says there are too many. Orders never go through here."""
    for i in range(3):
        j = f()
        if not isinstance(j, dict) or j.get("success") or j.get("code") != 510 or i == 2: return good(j)
        time.sleep(PAUSE / 2 * (i + 1))

class Market:
    """Public prices. No keys."""
    def __init__(s, api=API): s.api = api
    def clock(s):
        """How far this computer's clock is from MEXC's, in milliseconds. A wrong clock would make MEXC refuse every order."""
        a = time.time() * 1000; t = float(s.public("ping")); return t - (a + time.time() * 1000) / 2
    def public(s, p): return reading(lambda: http("GET", f"{s.api}/api/v1/contract/{p}"))
    def contract(s):
        d = s.public(f"detail?symbol={SYMBOL}"); d = next(x for x in d if x["symbol"] == SYMBOL) if isinstance(d, list) else d
        if d.get("state") != 0: raise Stop("MEXC has paused this contract")
        return dict(size=float(d["contractSize"]), least=float(d["minVol"]), step=float(d["volUnit"]), tick=float(d["priceUnit"]), api=d.get("apiAllowed", True))
    def quote(s):
        d = s.public(f"ticker?symbol={SYMBOL}"); d = next(x for x in d if x["symbol"] == SYMBOL) if isinstance(d, list) else d
        bid, ask, fair = float(d["bid1"]), float(d["ask1"]), float(d.get("fairPrice") or d["lastPrice"])
        if not 0 < bid <= ask < bid * 1.005 or abs((bid + ask) / 2 / fair - 1) > .02: raise Stop(f"the price looks wrong ({bid} / {ask}, fair {fair})")
        return bid, ask
    def closes(s, now, days):
        """The last finished days' closing prices, oldest first, from hourly prices, because MEXC's own days may end at another hour."""
        end = datetime(now.year, now.month, now.day, tzinfo=timezone.utc); a = int((end - timedelta(days=days)).timestamp()); z = int(end.timestamp())
        d = s.public(f"kline/{SYMBOL}?interval=Min60&start={a}&end={z}"); x = {int(t): float(c) for t, c in zip(d["time"], d["close"])}
        out = [x.get(a + i * 86400 + 82800) for i in range(days)]
        if any(c is None or not c > 0 for c in out): raise Stop("MEXC's past prices have a gap")
        return out
    def funding(s, after):
        d = s.public(f"funding_rate/history?symbol={SYMBOL}&page_num=1&page_size=100"); return sorted((int(x["settleTime"]), float(x["fundingRate"])) for x in d["resultList"] if int(x["settleTime"]) > after)

class Real(Market):
    """The real account. Longs and shorts are kept apart ("hedge mode"), so an order that closes can never open the other side by accident."""
    real = True
    def __init__(s, key, secret, api=API): super().__init__(api); s.key, s.secret, s.off = key, secret, None
    def private(s, method, p, x=None):
        body = json.dumps(x, separators=(",", ":")) if method == "POST" else ""; query = urllib.parse.urlencode(sorted((x or {}).items())) if method == "GET" else ""; s.off = s.clock() if s.off is None else s.off
        def send():
            t = str(int(time.time() * 1000 + s.off)); sign = hmac.new(s.secret.encode(), (s.key + t + (body or query)).encode(), hashlib.sha256).hexdigest()
            return http(method, f"{s.api}/api/v1/private/{p}" + (f"?{query}" if query else ""), {"ApiKey": s.key, "Request-Time": t, "Signature": sign}, body or None)
        return reading(send) if method == "GET" else good(send())
    def ready(s):
        if s.private("GET", "position/position_mode") != 1:      # an API-only sub-account has no screen to change this on, so the bot does it
            if s.private("GET", "position/open_positions"): raise Halt("the account is in one-way mode and holds a trade. Close it, and the bot switches to Hedge Mode by itself")
            try: s.private("POST", "position/change_position_mode", {"positionMode": 1})
            except Refused as e: raise Halt(f"MEXC would not switch the account to Hedge Mode ({e})")
            if s.private("GET", "position/position_mode") != 1: raise Halt("set the position mode to Hedge Mode in MEXC's futures settings")
            say("The account was switched to Hedge Mode.")
        if s.private("GET", "order/list/open_orders", {"page_num": 1, "page_size": 20}): raise Halt("there are open orders this bot did not place. Use a separate account for it")
    def equity(s):
        d = s.private("GET", "account/assets"); e = next((float(x["equity"]) for x in d or [] if x["currency"] == "USDT"), None)
        if e is None: raise Stop("MEXC shows no USDT in the futures wallet")
        return e
    def position(s):
        net = 0.0; sides = set()
        for x in s.private("GET", "position/open_positions") or []:
            v = float(x["holdVol"])
            if not v or x.get("state") == 3: continue
            if x["symbol"] != SYMBOL: raise Halt(f"there is another trade open ({x['symbol']}). Use a separate account for this bot")
            if x["openType"] != 2: raise Halt("the open trade is isolated, not cross. Close it, or change it to cross")
            sides.add(x["positionType"]); net += v if x["positionType"] == 1 else -v
        if len(sides) > 1: raise Halt("a long and a short are open at the same time")
        return net
    def order(s, side, vol, price, tag):
        x = dict(symbol=SYMBOL, price=price, vol=int(vol) if vol == int(vol) else vol, leverage=LEVERAGE, side=side, type=3, openType=2, positionMode=1, externalOid=tag)
        return s.private("POST", "order/create", x)
    def fate(s, tag):
        """How many contracts of an order were filled. None while that is not known, or if MEXC has never heard of it."""
        s.live = False
        try: d = s.private("GET", f"order/external/{SYMBOL}/{tag}")
        except Refused as e:
            if str(e).startswith("2040") or "not exist" in str(e).lower(): return None
            raise Stop(f"MEXC would not say what became of the last order ({e})")
        num = lambda k: float(d.get(k) or 0); s.live = bool(d) and int(d["state"]) not in (3, 4, 5)      # MEXC knows it and has not finished it
        s.deal = dict(tag=tag, price=num("dealAvgPrice"), fee=num("takerFee") + num("makerFee")) if d else None
        return float(d["dealVol"]) if d and int(d["state"]) in (3, 4, 5) else None
    wait = 2.0

class Pretend(Market):
    """The same steps with pretend money, at MEXC's real prices."""
    real, wait = False, 0.0
    def __init__(s, start, api=API):
        super().__init__(api); s.a = read("pretend.json") or dict(cash=float(start), vol=0.0, price=0.0, paid_to=int(time.time() * 1000), fees=0.0, funding=0.0)
    def save(s): write("pretend.json", s.a)
    def ready(s):
        if s.a["vol"]:
            for t, r in s.funding(s.a["paid_to"]):
                bid, ask = s.quote(); c = s.a["vol"] * s.contract()["size"] * (bid + ask) / 2 * r; s.a["cash"] -= c; s.a["funding"] += c; s.a["paid_to"] = t
            if s.equity() <= abs(s.a["vol"]) * s.contract()["size"] * s.quote()[0] * .01: say("The pretend account was wiped out."); s.a.update(cash=0.0, vol=0.0)
        else: s.a["paid_to"] = int(time.time() * 1000)
        s.save()
    def equity(s):
        if not s.a["vol"]: return s.a["cash"]
        bid, ask = s.quote(); return s.a["cash"] + s.a["vol"] * s.contract()["size"] * ((bid + ask) / 2 - s.a["price"])
    def position(s): return s.a["vol"]
    def order(s, side, vol, price, tag):
        bid, ask = s.quote(); k = s.contract()["size"]; px = ask if side in (1, 2) else bid; a = s.a; n = vol if side in (1, 2) else -vol
        a["cash"] += a["vol"] * k * (px - a["price"]) - vol * k * px * FEE; a["fees"] += vol * k * px * FEE; a["vol"] = round(a["vol"] + n, 8); a["price"] = px; a["last"] = [tag, vol]; s.save(); return {"orderId": "pretend"}
    def fate(s, tag): x = s.a.get("last"); s.deal = dict(tag=tag, price=s.a["price"], fee=x[1] * s.contract()["size"] * s.a["price"] * FEE) if x and x[0] == tag else None; return float(x[1]) if x and x[0] == tag else 0.0

# ---------- what the page says ----------
def signal(now, get=None):
    """The size the 3x level holds: 1.5 means a long worth 1.5 times the money, -2 a short worth twice the money, 0 cash."""
    try: m = (get or (lambda: http("GET", f"{SIGNAL}?t={int(now.timestamp())}")))()
    except Halt: raise Stop("the page refused the connection")
    try:
        day = datetime.strptime(m["as_of"], "%Y-%m-%d").replace(tzinfo=timezone.utc); row = next(r for r in m["sizes"]["rows"] if r["times"] == TIMES); side, size, price, ready = int(m["side"]), float(row["now"]), float(m["price"]), m["ready"]; real = float(row.get("real", size))
    except (KeyError, StopIteration, TypeError, ValueError): raise Stop("the page's data has a form this bot does not know")
    if day.date() != (now - timedelta(days=1)).date(): raise Stop(f"the page's last answer is for {m['as_of']}, not for the day that just ended")
    if not ready: raise Stop("today's answer is not final yet")
    if side not in (-1, 0, 1) or not 0 <= size <= MOST + 1e-9 or (side == 0) != (size == 0) or not 0 <= real <= size + 1e-9 or (size == 0) != (real == 0): raise Stop("the page's answer does not make sense")
    return dict(day=m["as_of"], size=round(side * size, 3), aim=round(side * real, 3), price=price)      # aim: what the plan's own trade is today. A long that made money has shrunk by itself, and whoever opens late opens at that

# ---------- one check ----------
def goal(size, equity, mid, k):
    """How many contracts make the trade `size` times the money. Rounded down, so it never goes over."""
    n = math.floor(abs(size) * equity / (mid * k["size"]) / k["step"] + 1e-9) * k["step"]; return math.copysign(n, size) if n >= k["least"] else 0.0

def money(ex):
    """The money a size is worked out from. An empty answer must never turn into a decision to hold nothing."""
    e = ex.equity()
    if not e > 0: raise Stop("the account shows no money")
    return e

def words(size): return "cash" if not size else f"a {'long' if size > 0 else 'short'} of {abs(size):.2f} times the money"

def record(st, ex, what, vol, price):
    p = path("trades.csv" if ex.real else "pretend_trades.csv"); new = not os.path.exists(p)
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new: w.writerow(["time_utc", "what", "contracts", "limit_price", "answer_for"])
        w.writerow([f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}", LABEL + what, vol, price, st.get("day")])

# ---------- what we got against what the plan expected ----------
# This only watches. Whatever goes wrong in here can never stop or change a trade.
SLOW, POOR, MOVED, GAP, SHAPE = 60, .2, 1.0, .03, .08      # minutes after the close; % worse than the price on the screen; % the market moved against us before the order; a growing gap to the plan; a wrong size
PLAN_FEE, PLAN_LONG, PLAN_SHORT = .0013, .12, .05          # what the plan's own test charges: each order, and a year of holding a long or a short
def score_file(ex): return "score.json" if ex.real else "pretend_score.json"
def closed(day): return datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() + 86400
def filled(ex, st, o, vol):
    """One line for every order: the plan's price, the price on the screen when it was sent, the price really paid, how late, and the fee."""
    try:
        pg = st.get("page"); d = getattr(ex, "deal", None) or {}; paid = d.get("price") if d.get("tag") == o["tag"] else 0
        if not pg or not vol or not o.get("seen"): return
        w = o["way"]; late = (o["time"] - closed(pg["day"])) / 60; moved = (o["seen"] / pg["price"] - 1) * 100 * w; worse = (paid / o["seen"] - 1) * 100 * w if paid else None
        x = dict(time_utc=f"{datetime.fromtimestamp(o['time'], timezone.utc):%Y-%m-%d %H:%M:%S}", what=LABEL + ("buy" if w > 0 else "sell"), contracts=vol, plan_day=pg["day"], plan_price=pg["price"], seen_price=o["seen"], paid_price=paid or "", minutes_after_close=round(late, 1), moved_against_pct=round(moved, 3), worse_than_seen_pct="" if worse is None else round(worse, 3), fee=round(d.get("fee") or 0, 4) if paid else "")
        p = path("fills.csv" if ex.real else "pretend_fills.csv"); new = not os.path.exists(p)
        with open(p, "a", newline="", encoding="utf-8") as f:
            c = csv.DictWriter(f, list(x))
            if new: c.writeheader()
            c.writerow(x)
        if LABEL: return
        st.setdefault("fills", []).append([round(late, 1), round(moved, 3), None if worse is None else round(worse, 3)]); st["fills"] = st["fills"][-40:]; bad = []
        if late > SLOW and st.get("goal"): bad.append(f"it was {late / 60:.1f} hours after the day closed")
        if moved > MOVED and pg["day"] == st.get("day", pg["day"]): bad.append(f"the price had moved {moved:.1f}% against us since the close")
        if worse is not None and worse > POOR: bad.append(f"the price was {worse:.2f}% worse than the one on the screen")
        if bad: warn(ex, "An order went through, but " + " and ".join(bad) + ".")
    except Exception as e: say(f"(the order could not be written down: {type(e).__name__} {str(e)[:60]})")

def warn(ex, t):
    a = read(score_file(ex), {}); a["warnings"] = (a.get("warnings", []) + [[f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M}", t]])[-30:]; write(score_file(ex), a); tell(t)

def rebase(ex):
    """After a test or a rehearsal the account is a little smaller for a reason that has nothing to do with the plan."""
    a = read(score_file(ex))
    if a and "v" in a: a["again"] = True; write(score_file(ex), a)

def score(ex, st):
    """Keeps a second, perfect account that trades at the plan's own closing prices, and compares. Both are marked at the same moment's price."""
    try:
        pg = st.get("page")
        if not pg or st.get("pending") or st.get("last"): return
        a = read(score_file(ex), {}); bid, ask = ex.quote(); mid = (bid + ask) / 2; eq = ex.equity(); k = ex.contract(); have = ex.position()
        if eq <= 0: return
        sign = lambda x: (x > 0) - (x < 0); news = []
        if "v" not in a: a.update(since=pg["day"], day="", v=1.0, q=0.0, k=0.0, last=pg["price"], wait=sign(pg["size"]), unit=1 / eq, ratio=None, best=1.0, idx=1.0, sent=st.get("sent", 0), hist=[], trades=[], open=None, over=None)
        if pg["day"] > a["day"]:
            days = (closed(pg["day"]) - closed(a["day"])) / 86400 if a["day"] else 0
            if days > 1.5: news.append(f"{days - 1:.0f} {'day was' if days < 2.5 else 'days were'} missed before {pg['day']}. A decision on {'that day' if days < 2.5 else 'those days'} came late or not at all.")      # the page only gives the newest day, so the perfect account missed them too
            a["v"] += a["q"] * (pg["price"] - a["last"]) - abs(a["q"]) * a["last"] * (PLAN_LONG if a["q"] > 0 else PLAN_SHORT) * days / 365; a["last"] = pg["price"]; a["day"] = pg["day"]
            if a["wait"] and sign(pg["size"]) != a["wait"]: a["wait"] = 0      # a trade that was under way at the start is not ours, and not the perfect account's either
            size = 0.0 if a["wait"] else pg["size"]; before = a["v"]
            if abs(size - a["k"]) > 5e-4: q = (pg.get("aim", size) if size else 0.0) * a["v"] / pg["price"]; q = min(q, a["q"]) if q > 0 and a["q"] > 0 else q; a["v"] -= abs(q - a["q"]) * pg["price"] * PLAN_FEE; turned = sign(size) != sign(a["k"])
            else: q, turned = a["q"], False
            if turned:
                if a["open"]: a["over"] = dict(a["open"], end=pg["day"], plan=round((a["v"] / a["open"]["v0"] - 1) * 100, 1))
                a["open"] = dict(start=pg["day"], side=sign(size), v0=a["v"] if a["k"] else before, i0=None if a["k"] else a["idx"]) if size else None      # after a turn, the new trade starts from what the old one left
            a.update(q=q, k=size)
        ideal = a["v"] + a["q"] * (mid - a["last"]); mine = have * k["size"] * mid / eq; want = a["q"] * mid / ideal; off = abs(mine - want) > max(SHAPE * max(1.0, abs(want)), 1.5 * k["least"] * k["size"] * mid / eq)
        was = a.get("was"); fresh = a["ratio"] is None or a.pop("again", None)
        if was and not fresh and a["sent"] == st.get("sent", 0) and have == was[0]:                      # no order since the last look, so the money can only have moved with the price. Anything more was put in or taken out
            due = was[1] + have * k["size"] * (mid - was[2])
            if due > 0 and abs(eq / due - 1) > .02: a["unit"] *= due / eq
        a["was"] = [have, eq, mid]
        if fresh: a["ratio"] = a["ratio"] or 1.0; a["unit"] = a["ratio"] * ideal / eq
        ratio = eq * a["unit"] / ideal
        if a["sent"] == st.get("sent", 0) and not off and abs(ratio / a["ratio"] - 1) > .015: a["unit"] *= a["ratio"] / ratio; ratio = a["ratio"]      # nothing was traded and the size is right, so money went in or out
        a.update(ratio=ratio, sent=st.get("sent", 0), idx=eq * a["unit"], best=max(a["best"], ratio))
        if off and a.get("told_size") != a["day"]: a["told_size"] = a["day"]; news.append(f"The size does not match the plan. The plan holds {words(round(want, 2))}, the account {words(round(mine, 2))}.")
        if ratio < a["best"] * (1 - GAP): news.append(f"The account has fallen {(1 - ratio / a['best']) * 100:.1f}% behind the plan."); a["best"] = ratio
        if not a["hist"] or a["hist"][-1][0] < a["day"]: a["hist"] = (a["hist"] + [[a["day"], round(a["idx"], 5), round(ideal, 5), round((ratio - 1) * 100, 2)]])[-1500:]
        done = a["over"]
        if done and (not have or sign(have) != done["side"]):
            f = st.pop("fills", []); w = [x[2] for x in f if x[2] is not None]; got = round((a["idx"] / done["i0"] - 1) * 100, 1); a["trades"] = (a["trades"] + [dict(start=done["start"], end=done["end"], side=done["side"], plan=done["plan"], got=got, orders=len(f), slowest=max([x[0] for x in f], default=None), worse=round(sum(w) / len(w), 3) if w else None)])[-300:]; a["over"] = None
            if a["open"] and a["open"]["i0"] is None: a["open"]["i0"] = a["idx"]
        write(score_file(ex), a)
        if done and not a["over"]: x = a["trades"][-1]; tell(f"Trade finished. The plan made {x['plan']:+.1f}%, the account {x['got']:+.1f}%." + (f" {x['orders']} orders, the slowest {x['slowest']:.0f} minutes after the close" + (f", on average {abs(x['worse']):.2f}% {'worse' if x['worse'] > 0 else 'better'} than the price on the screen." if x["worse"] is not None else ".") if x["orders"] else ""))
        for t in news: warn(ex, t)
    except Exception as e: say(f"(the comparison with the plan did not work: {type(e).__name__} {str(e)[:60]})")

def versus(ex):
    a = read(score_file(ex), {})
    return "" if a.get("ratio") is None else f"Against the plan since {a['since']}: {(a['ratio'] - 1) * 100:+.1f}%, {len(a['trades'])} finished trades."

FORGET = 6 * 86400                       # MEXC only looks orders up for seven days
GONE = 600                              # seconds after which an order MEXC has never heard of cannot still be on its way
def gone(o): return time.time() - o["time"] >= (120 if o.get("busy") else GONE)      # one that MEXC turned away for being too busy: it is still asked about for two minutes, because that answer could be wrong
def resolve(ex, st, save):
    """Finds out what became of the last order, and waits until the account shows it. Nothing new is sent before that, even after a crash."""
    o = st.get("last")
    if not o: return
    seen = []
    for _ in range(12):
        f = None if time.time() - o["time"] > FORGET else ex.fate(o["tag"]); have = ex.position()
        seen = (seen + [have])[-3:]
        if f is None and not (o.get("opens") and getattr(ex, "live", False)) and gone(o) and len(seen) == 3 and max(seen) - min(seen) < 1e-6: f = max(0.0, min((have - o["before"]) * o["way"], o.get("vol", 0.0)))      # MEXC sometimes loses sight of an order, so the account decides, once it reads the same three times. An opening order that is still live is waited for, or it could double the trade. A closing one never holds up the exit: a second one cannot open anything
        if f is not None:
            want = o["before"] + o["way"] * f
            if abs(have - want) < 1e-6: st.update(last=None, holds=have, sent=st.get("sent", 0) + 1); save(); filled(ex, st, o, f); return
        beat(); time.sleep(ex.wait)
    if f is not None and time.time() - o["time"] > 1800: raise Halt(f"the last order should have left {want:g} contracts, but the account holds {have:g}")
    raise Stop("the last order is not settled in the account yet. Nothing more is sent now, and the next check looks again")

def steady(ex, st, save):
    """What the account holds, believed only when it agrees with what the last confirmed order left. One old or empty answer must never cause a second order or a false alarm."""
    for i in range(5):
        have = ex.position()
        if abs(have - st.get("holds", 0.0)) < 1e-6:
            if st.pop("odd", None): save()
            return have
        time.sleep(ex.wait * 2)
    first = st.setdefault("odd", time.time()); save()
    if time.time() - first >= GONE and st.get("pending") and not st.get("goal"): st["holds"] = have; st.pop("odd"); save(); return have      # on the way out, whatever is there is closed
    if time.time() - first >= 1500: raise Halt(f"the account holds {have:g} contracts, but the bot left {st.get('holds', 0.0):g}. It was changed by hand or liquidated")
    raise Stop(f"the account shows {have:g} contracts and the bot left {st.get('holds', 0.0):g}. It looks again before doing anything")

def settle(ex, st, save, k):
    """Sends orders until the account holds the goal. It always looks at what the account really holds first, so a lost answer or a crash cannot double a trade."""
    for i in range(6):
        resolve(ex, st, save); have, want = steady(ex, st, save), st["goal"]
        if want * st.get("aim", 0.0) > 0 and (not have or have * want > 0 and abs(want) > abs(have)):      # an opening that waited is worked out again from today's price and money, so it can never come out above the page's size
            bid, ask = ex.quote(); n = goal(st["aim"], money(ex), (bid + ask) / 2, k); want = have if have and abs(n) < abs(have) else n
            if want != st["goal"]: st["goal"] = want; save()
        beat(); gap = want - have
        if abs(gap) < k["least"] - 1e-9 or have * want > 0 and abs(gap) <= abs(want) * .01: st["pending"] = False; save(); return True
        bid, ask = ex.quote(); closing = have != 0 and (have * want <= 0 or abs(want) < abs(have))
        vol = abs(have) if closing and have * want <= 0 else abs(gap); up = have < 0 if closing else want > 0
        side = (2 if have < 0 else 4) if closing else (1 if want > 0 else 3)
        t = k["tick"]; price = round(math.ceil(ask * (1 + REACH) / t) * t if up else math.floor(bid * (1 - REACH) / t) * t, 8); vol = round(vol / k["step"]) * k["step"]; tag = secrets.token_hex(12); st["last"] = dict(tag=tag, vol=vol, before=have, way=1 if side in (1, 2) else -1, opens=side in (1, 3), time=time.time(), seen=ask if up else bid); save()
        what = {1: "Buy", 2: "Close short", 3: "Short", 4: "Sell"}[side]
        try: ex.order(side, vol, price, tag); say(f"{what} {vol * k['size']:.4f} BTC at about ${ask if up else bid:,.0f}{'' if ex.real else ' (pretend)'}"); record(st, ex, what, vol, price)
        except Stop as e:
            if "(510:" in str(e): st["last"]["busy"] = True; save()
            say(f"No clear answer to the order, so checking the account: {e}")
        except Refused as e:
            st["last"] = None; save()
            if str(e).startswith("7008") and want and have * want > 0:      # what is left to trade is under MEXC's smallest order, so the trade is close enough
                say("The rest is under MEXC's smallest order, so it stays as it is."); st.update(goal=have, holds=have, pending=False); save(); return True
            if closing: raise Stop(f"MEXC refused to close the trade ({e}). You can also close it by hand in the app")
            raise Stop(f"MEXC refused the order ({e})")
    resolve(ex, st, save); raise Stop("the order is only partly done. The next check goes on")

def leave(ex, st, save, k):
    """Finishes an emergency exit, also after a crash halfway. Then it stays out until the page starts a new trade."""
    if st["pending"]: settle(ex, st, save, k)
    way = st.pop("leaving"); st.update(joined=False, skip=way); save()
    tell(f"Emergency exit: the page is not answering, and the price closed on the wrong side of its 50-day average, so the {'long' if way > 0 else 'short'} was closed. It waits for the next new trade.")

def emergency(ex, st, now, save, k, why):
    """The page has given no answer for LATE hours and a trade is open. A long always ends when a day closes below the 50-day average, and a short
    when one closes above it, so that much can be decided here, from MEXC's own prices. It can only close a trade, never open one."""
    if not (st.get("joined") and st["size"]) or now.hour < LATE: return False
    try: c = ex.closes(now, 50)
    except (Stop, Halt, Refused, KeyError, TypeError, ValueError) as e: say(f"The emergency exit could not read past prices: {str(e)[:80]}"); return False
    gap = c[-1] / (sum(c) / len(c)) - 1; way = 1 if st["size"] > 0 else -1
    if gap * way > -NEAR: return False
    st.update(goal=0.0, size=0.0, day=(now - timedelta(days=1)).strftime("%Y-%m-%d"), pending=True, leaving=way); save(); say(f"The page is not usable: {why}."); leave(ex, st, save, k); return True

def check(ex, st, now, save, start=None, get=None):
    """Makes the account match the page. `st` is what the bot remembers between checks."""
    if st.get("halted"): raise Halt(st["halted"])
    ex.ready(); have = ex.position(); k = ex.contract()
    if ex.real and not k["api"]: raise Halt("MEXC has switched off automated trading for this contract")
    if not st:
        if have: raise Halt("the account already holds a Bitcoin trade. Close it before starting the bot")
        e = ex.equity()
        if start and e > start * 1.05: raise Halt(f"the futures account holds ${e:,.0f}, more than the ${start:,.0f} in settings.json. Move the rest out, or change the setting")
        if e < 20: raise Halt(f"the futures account holds only ${e:,.2f}")
        st.update(size=0.0, holds=0.0, goal=0.0, pending=False, day=None, joined=False, start=e); save()
    if not st["pending"] and not st.get("last"): steady(ex, st, save)
    if "leaving" in st: leave(ex, st, save, k)
    try: s = signal(now, get); s.setdefault("aim", s["size"]); st["page"] = dict(day=s["day"], price=s["price"], size=s["size"], aim=s["aim"])
    except Stop as e:
        if st["pending"]:                                  # a decision that is half carried out is finished without the page. An old one is only finished on the way out
            if st["day"] != (now - timedelta(days=1)).strftime("%Y-%m-%d"):
                if st.get("last"): resolve(ex, st, save)
                if st["goal"] * st["holds"] < 0: st.update(goal=0.0, size=0.0); save()      # the old trade had to end anyway. The new one waits for the page
                elif abs(st["goal"]) > abs(st["holds"]):   # an old opening or increase waits for tonight's page. Without one, only that is dropped, never the trade that is there
                    if now.hour < LATE: raise
                    st.update(size=st["size"] * st["holds"] / st["goal"], goal=st["holds"], pending=False); save(); raise
            settle(ex, st, save, k); raise
        if emergency(ex, st, now, save, k, e): return st
        raise
    bid, ask = ex.quote(); mid = (bid + ask) / 2; now_ = st["size"]; smaller = s["size"] == 0 or s["size"] * now_ > 0 and abs(s["size"]) <= abs(now_)
    if abs(mid / s["price"] - 1) > .25 and not smaller:
        why = f"the price moved over 25% since the day ended (${s['price']:,.0f} to ${mid:,.0f})"
        if not now_ or s["size"] * now_ > 0:
            if st["pending"] and not st["goal"]: settle(ex, st, save, k)      # an exit that was interrupted is finished first
            raise Stop(why)
        s["size"] = s["aim"] = 0.0                         # the page turned round: the old trade is still closed, and only the new one waits
    if st.get("decided") == s["day"] and not st["pending"] and not smaller and st["joined"] and s["size"] != now_: s["size"] = s["aim"] = now_ if s["size"] * now_ > 0 or not now_ else 0.0      # one decision a day. Later the same day it can only get smaller
    if not st["joined"]:                                   # a trade that is already under way is left alone: its size and entry belong to another price
        if s["size"] and (st["day"] is None or s["size"] * st.get("skip", 0) > 0): st.update(skip=s["size"], day=s["day"]); save(); say(f"The page is already in {words(s['size'])}. Waiting for the next new trade."); return st
        st["joined"] = True
    if abs(s["size"] - st["size"]) > 5e-4:
        if 0 < s["size"] < st["size"] and st.get("last"): resolve(ex, st, save)      # first what the last order really did
        g = goal(s["aim"], money(ex), mid, k) if s["size"] else 0.0
        if 0 < s["size"] < st["size"]: g = min(g, max(st["holds"], st["goal"] if st["pending"] else 0.0))      # a smaller long is never a purchase. (The page never makes an open long bigger: a bigger answer means this bot is behind)
        st.update(goal=g, size=s["size"], aim=s["aim"], day=s["day"], pending=True); save(); tell(f"New answer: {words(s['size'])}.")
    elif st["pending"] and s["aim"] * st["goal"] > 0: st["aim"] = s["aim"]
    st["day"] = s["day"]
    if st["pending"]: settle(ex, st, save, k)
    st["decided"] = s["day"]; save(); return st

# ---------- running it ----------
def settings():
    c = read("settings.json")
    if c is None: write("settings.json", DEFAULTS); c = dict(DEFAULTS)
    return {**DEFAULTS, **c}
def keys():
    k = read("keys.json"); k = k or {"key": os.environ.get("MEXC_KEY", ""), "secret": os.environ.get("MEXC_SECRET", "")}
    if not k["key"] or not k["secret"]: raise Halt("no keys yet. Run: python mexc_bot.py keys")
    return k["key"], k["secret"]
def account():
    c = settings(); real = str(c["real_money"]).strip().lower() == "yes"
    if not real: return Pretend(float(c["start_money"])), "pretend_state.json", float(c["start_money"])
    here = str(c["country_i_am_in"]).strip().lower()
    if not here: raise Halt("write the country you are in now in settings.json")
    if here in BARRED: raise Halt(f"MEXC does not allow trading from {c['country_i_am_in']}. Leave real_money on \"no\" until you are somewhere it does")
    if place() in BARRED_CODES: raise Halt(f"this computer is in a country MEXC does not serve ({place()}), so no real orders are sent from it")
    return Real(*keys()), "state.json", float(c["start_money"])

def ours(n):
    """After a reboot the number in an old lock can belong to another program, or to another of the bots."""
    try:
        with open(f"/proc/{n}/cmdline", "rb") as f: c = f.read().decode("utf-8", "replace")
        return "bot.py" in c and (HERE + os.sep in c or os.path.realpath(os.readlink(f"/proc/{n}/cwd")) == os.path.realpath(HERE))
    except OSError: return True

def lock():
    """Two copies must never trade at once. A lock older than ten minutes is left over from a crash."""
    p = path("running.lock")
    if os.path.exists(p):
        age = time.time() - os.path.getmtime(p); alive_ = age <= 600; n = 0
        if os.name == "posix":
            try:
                with open(p) as f: n = int(f.read() or 0)
                if n:
                    try: os.kill(n, 0)
                    except PermissionError: pass      # it runs, under another user
                    alive_ = age <= 7200 and n != os.getpid() and ours(n)
            except (OSError, ValueError): alive_ = alive_ and not n
        if not alive_: os.remove(p)
    try: d = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(d, str(os.getpid()).encode()); os.close(d); return p
    except FileExistsError: raise Stop("another copy is running")

def beat():
    """Shows that this copy is still at work, so its lock never looks left over."""
    p = path("running.lock")
    try:
        with open(p) as f: mine = f.read() == str(os.getpid())
        if mine: os.utime(p)
    except OSError: pass
def unlock(p):
    """Takes away its own lock, never another copy's."""
    try:
        with open(p) as f: mine = f.read() == str(os.getpid())
        if mine: os.remove(p)
    except OSError: pass

TALK = 3                                # hours after the day ended before a check that is not finished yet is worth a daily message
def report(st, why=None, now=None):
    """One message to the phone every day: looked and nothing to do, looked and did something, or there is a problem (`why`). Never an amount of money. It can never stop the bot."""
    try:
        if not (read("settings.json") or {}).get("phone_alerts"): return
        now = now or datetime.now(timezone.utc); day = (now - timedelta(days=1)).strftime("%Y-%m-%d"); a = read("daily.json", {}); size = st.get("size", 0.0) if st.get("joined") else 0.0
        if why is None:
            if a.get("done") == day or st.get("day") != day: return
            if size and not st.get("holds"): t = f"The plan wants {words(size)}, but that is under MEXC's smallest trade for this account, so nothing was done."
            elif abs(size - a.get("size", 0.0)) > 5e-4: t = f"Done: it changed to {words(size)}, and the account shows it." if size else "Done: the trade was closed, and it is now in cash."
            else: t = f"Nothing to do: it keeps {words(size)}." if size else "Nothing to do: it stays in cash."
            say(t)
            if phone(f"Daily check. {t}"): write("daily.json", {**a, "done": day, "size": size})
        else:
            if a.get("problem") == day or not st.get("pending") and (a.get("done") == day or now.hour < TALK and not st.get("halted")): return
            t = f"It is stopped and needs you: {why}." if st.get("halted") else f"It wants to change to {words(size)}, but there is a problem: {why}. It keeps trying." if st.get("pending") else f"There is a problem, so nothing was done yet: {why}. It keeps trying."
            if phone(f"Daily check. {t}"): write("daily.json", {**a, "problem": day})
    except Exception as e: say(f"(the daily message failed: {type(e).__name__}: {str(e)[:60]})")

def stopped():
    """While it is stopped on purpose, one line a day, so silence always means something is wrong."""
    a = read("daily.json", {}); d = f"{datetime.now(timezone.utc):%Y-%m-%d}"
    if a.get("stopped") != d and phone("Daily check. It is stopped because you closed it. It does nothing until you type resume."): write("daily.json", {**a, "stopped": d})

def sure(ex, known):
    """What the account holds. An answer that is not what the bot remembers, or an empty one, is only believed after it stays the same for a while: MEXC sometimes shows no trade for a moment."""
    have = ex.position()
    if have and (known is None or abs(have - known) < 1e-6): return have
    for _ in range(8):
        beat(); time.sleep(ex.wait * 1.5)
        if abs(ex.position() - have) > 1e-6: raise Stop("the account shows different trades from one moment to the next")
    return have
def finish_close(ex, st, save):
    """Closes whatever the account holds, also after a halt or an order that never settled."""
    o = st.get("last")
    if o:
        try: resolve(ex, st, save)
        except Halt: st["last"] = None; save()
        except Stop:
            if not gone(o): raise
            st["last"] = None; save()
    st.update(goal=0.0, size=0.0, pending=True, closing=True); save(); sent = st.get("sent", 0)
    if st.get("odd") is None and not st.get("seen_close"): st.update(holds=sure(ex, st.get("holds")), seen_close=True); save()
    st.setdefault("holds", 0.0); settle(ex, st, save, ex.contract()); time.sleep(ex.wait)
    if ex.position() if st.get("sent", 0) > sent else sure(ex, 0.0): raise Stop("the account still shows a trade")
    for x in ("closing", "seen_close"): st.pop(x, None)
    save()

def once():
    p = None; name = None; st = {}
    try:
        if os.path.exists(path("STOP")):
            c = settings(); name = "state.json" if str(c["real_money"]).lower() == "yes" else "pretend_state.json"; st = read(name, {})
            if st.get("closing") or any(os.path.exists(path(n)) for n in ("rehearsal.json", "pretend_rehearsal.json")): p = lock(); ex, name, _ = account(); tidy(ex)
            if st.get("closing"): finish_close(ex, st, lambda: write(name, st)); tell("Closed. Everything is in cash, and it stays out until you type resume.")
            else: say("Stopped by the STOP file. It stays out until you type resume.")
            stopped(); return
        p = lock(); ex, name, start = account(); tidy(ex); st = read(name, {}); check(ex, st, datetime.now(timezone.utc), lambda: write(name, st), start)
        say(f"{'REAL' if ex.real else 'Pretend'} account ${ex.equity():,.2f}. Holding {words(st['size']) if st.get('joined') else 'cash'}.")
        fine(); score(ex, st); write(name, st); report(st)
    except Stop as e: say(f"No trade this time: {e}."); trouble(e); report(st, e)
    except Refused as e: say(f"MEXC said no: {e}."); trouble(f"MEXC said no ({e})"); report(st, f"MEXC said no ({e})")
    except Exception as e:                                 # anything unforeseen: nothing more is done now, and the next check starts afresh
        if not isinstance(e, Halt): say(f"Something unexpected: {type(e).__name__}: {str(e)[:120]}."); trouble(f"something unexpected ({type(e).__name__})"); report(st, f"something unexpected ({type(e).__name__})"); return
        if name and st and not st.get("halted") and "refused the connection" not in str(e): st["halted"] = str(e); write(name, st)
        if not st.get("halted"): a = read("alive.json", {}); news = time.time() - a.get("asked", 0) >= 86400; write("alive.json", {**a, "asked": time.time() if news else a["asked"]})
        else: news = not st.get("told"); st["told"] = True
        if name and st.get("halted"): write(name, st)
        (tell if news else say)(f"STOPPED, please look: {e}." + (" When it is fixed, run: python mexc_bot.py resume" if st.get("halted") else ""))
        if st.get("halted") and not news: report(st, e)
    finally:
        if p: unlock(p)

def awake():
    """Asks Windows not to go to sleep while the bot runs."""
    try:
        import ctypes; ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    except Exception: pass

def ask(q, ok=lambda x: True, hint="Please try again."):
    while True:
        x = input(q + " ").strip()
        if ok(x): return x
        print(hint)

def holding(st): return bool(st and (st.get("holds") or st.get("goal") or st.get("pending") or st.get("last")))
def setup():
    c = settings()
    if str(c["real_money"]).lower() == "yes" and (holding(read("state.json")) or holding(read("rehearsal.json"))):
        print("\nThis bot is in a REAL trade, so nothing about the trading can be changed now. Only the phone messages can.\nTo change more, type close first.\n")
        if ask("Messages on your phone? Type yes or no:", lambda x: x.lower() in ("yes", "no")).lower() == "yes": c["phone_alerts"] = c["phone_alerts"] or "d-" + secrets.token_urlsafe(18); print(f"Subscribe in the ntfy app to: {c['phone_alerts']}")
        else: c["phone_alerts"] = ""
        write("settings.json", c); phone("Test: messages work."); return
    print("\nThis sets up the bot. You can run it again at any time.\n")
    real = ask("Pretend money or real money? Type pretend or real:", lambda x: x.lower() in ("pretend", "real")).lower() == "real"
    if real:
        c["country_i_am_in"] = ask("Which country are you in right now?", bool)
        if c["country_i_am_in"].strip().lower() in BARRED: print(f"\nMEXC does not allow trading from {c['country_i_am_in']}. The bot stays on pretend money."); real = False
    num = lambda x: x.replace(".", "", 1).isdigit() and float(x) >= 20
    if not real: c["start_money"] = float(ask("How many dollars does it start with? (20 or more)", num, "Type a number, such as 100."))
    c["real_money"] = "no"
    if ask("Messages on your phone when something changes, or when the bot or this computer stops working? They hold no amounts. Type yes or no:", lambda x: x.lower() in ("yes", "no")).lower() == "yes":
        c["phone_alerts"] = c["phone_alerts"] or "d-" + secrets.token_urlsafe(18); print(f"\nInstall the free app ntfy, tap +, and subscribe to this exact name:\n   {c['phone_alerts']}\nKeep the name to yourself.\n"); write("settings.json", c); input("Press Enter when you have done that, and a test message is sent: "); print("Sent. If nothing arrives within a minute, check the name.\n" if phone("Test: messages work.") else "It could not be sent. Check the internet connection and run the setup again.\n")
    else: c["phone_alerts"] = ""
    if os.name == "nt": c["computer_is_on"] = "part of the day" if ask("Is this computer on all day, or only for a few hours? Type all or part:", lambda x: x.lower() in ("all", "part")).lower() == "part" else "all day"
    write("settings.json", c)
    if real:
        main("keys")
        while not checklist():
            x = ask("\nFix the lines that say STOP, then press Enter to check again. Type keys to enter the keys again, or no to leave it on pretend money:").lower()
            if x == "no": real = False; break
            if x == "keys": main("keys")
        if real:
            c["start_money"] = math.ceil(Real(*keys()).equity() * 100) / 100
            if ask(f"\nThe account holds ${c['start_money']:,.2f}. Is that the right account, with only the money for this in it? Type YES to go on:") == "YES":
                c["real_money"] = "yes"; write("settings.json", c); passed = False      # it stays on only if the small orders work
                try: passed = main("test")
                except (Stop, Halt, Refused) as e: print(f"\nThe order test did not finish: {e}.\nPlease look at this account in MEXC's app: a small test trade may still be open.")
                finally:
                    if not passed: c["real_money"] = "no"; write("settings.json", c)
                if passed: print("\nReal money is ON.")
        if c["real_money"] == "no": print("\nReal money stays off.")
    if c["real_money"] == "no": print("\nIt runs with pretend money.")
    if not os.path.exists("/usr/local/bin/bot"): print("To start it: python mexc_bot.py loop\n")

def checklist():
    """Every single thing a real trade needs, one line each. It never trades. True when all is well."""
    ok = []; now = datetime.now(timezone.utc); ex = None
    def step(name, f):
        try: r = f(); say(f"  OK    {name}{': ' + r if r else ''}"); ok.append(True)
        except (Stop, Halt, Refused) as e: say(f"  STOP  {name}: {e}"); ok.append(False)
        except Exception as e: say(f"  STOP  {name}: {type(e).__name__} {str(e)[:80]}"); ok.append(False)
    def country():
        if place() in BARRED_CODES: raise Stop(f"this computer is in {place()}, which MEXC does not serve")
        return place() or "could not be told"
    def money():
        e = ex.equity()
        if e < 20: raise Stop(f"only ${e:,.2f} in the futures wallet. Move USDT there with Transfer")
        return f"${e:,.2f}"
    def contract():
        if not ex.contract()["api"]: raise Stop("MEXC has switched off automated trading for it")
    def mode(): ex.ready(); return "Hedge Mode, no other orders"
    def holds(): p = ex.position(); return f"{p:g} contracts" if p else "no trade open"
    def phone_(): return "set up" if (read("settings.json") or {}).get("phone_alerts") else "not set up"
    ex = Real(*keys()); say("Checking everything. Nothing is traded.")
    step("Country of this computer", country); step("MEXC answers", lambda: f"clock {abs(ex.clock()):.0f} ms apart"); step("Bitcoin contract", contract); step("The keys work", lambda: (ex.private("GET", "account/assets"), "")[1])
    step("Account mode", mode); step("Money in the futures wallet", money); step("Open trade", holds); step("Past prices for the emergency exit", lambda: f"{len(ex.closes(now, 50))} days")
    step("Today's answer from the page", lambda: words(signal(now)["size"])); step("Phone messages", phone_)
    say("Everything is ready." if all(ok) else "Not ready yet. Fix the lines that say STOP, then check again."); return all(ok)

def order_test(ex, say_ok=None):
    """Smallest long, close, smallest short, close. Each step is read back from the account."""
    ex.ready(); k = ex.contract(); before = ex.equity(); b, a = ex.quote()
    if ex.position(): raise Halt("the account already holds a trade, so the test did not start")
    st = dict(day="test", holds=0.0, goal=0.0, pending=True)
    n = max(k["least"], math.ceil(TEST / (b * k["size"]) / k["step"]) * k["step"])                # MEXC also has a smallest order in dollars
    for g, n in ((n, "long"), (0.0, "closed"), (-n, "short"), (0.0, "closed")):
        st.update(goal=g, pending=True); settle(ex, st, lambda: write("order_test.json", st), k)
        if abs(ex.position() - g) > 1e-9: raise Halt(f"the test stopped at \"{n}\". Look at the account in MEXC's app")
        say(f"  {n}: right")
    return before - ex.equity()

PLAY = (4.0, 3.22, 2.18, -4.0, -2.77, 0.0)      # the January 2023 long, then the autumn 2026 short
def play_file(ex): return "rehearsal.json" if ex.real else "pretend_rehearsal.json"
def tidy(ex):
    """Closes what a rehearsal left open after a power cut or a lost connection, before the bot does anything else."""
    n = play_file(ex); st = read(n)
    if st is None: return
    finish_close(ex, st, lambda: write(n, st)); os.remove(path(n)); rebase(ex); tell("A rehearsal was cut short. Its trade is closed now.")

def patient(f, tries=12):
    """MEXC sometimes says it gets too many questions. In a rehearsal that means waiting a moment, not giving up with a trade open."""
    for i in range(tries):
        try: return f()
        except Stop as e:
            if i == tries - 1: raise
            say(f"Trying again: {e}"); beat(); time.sleep(PAUSE * (1 + i / 2))

def rehearse(ex):
    """A made-up week, sent through the same check() as a real one, with the whole account. What the bot remembers is read back from
    its file at every step, as after a restart. Whatever goes wrong, the trade is closed. Returns what it cost."""
    global LABEL
    n = play_file(ex); now = datetime.now(timezone.utc); before = patient(ex.equity); st = {}; save = lambda: write(n, st); k = patient(ex.contract); LABEL = "Rehearsal: "
    try:
        for i, size in enumerate((0.0,) + PLAY):
            t = now + timedelta(days=i); bid, ask = patient(ex.quote); mid = (bid + ask) / 2; st = read(n, {}) if i else {}
            page = dict(as_of=f"{t - timedelta(days=1):%Y-%m-%d}", side=(size > 0) - (size < 0), price=mid, ready=True, sizes=dict(rows=[dict(times=TIMES, now=abs(size))]))
            patient(lambda: check(ex, st, t, save, get=lambda: page))
            have, e = patient(ex.position), patient(ex.equity); real = have * k["size"] * mid / e; b2, a2 = patient(ex.quote); m = (b2 + a2) / 2 / mid - 1; real *= 1 + m; due = size * (1 + m) / (1 + size * m)      # the price may have moved since the order
            if abs(have - st["goal"]) > max(abs(st["goal"]) * .01, k["least"]) or abs(real - due) > .08 + k["least"] * k["size"] * mid / e: raise Halt(f"it should hold {words(size)}, but it holds {real:.2f} times")
            say(f"  RIGHT  {'in cash' if not size else f'{abs(size) * 100:.0f}% ' + ('long' if size > 0 else 'short')}, and the account shows {have:g} contracts"); time.sleep(PAUSE)
    except BaseException as e:
        say(f"The rehearsal stopped: {str(e) or type(e).__name__}. Closing its trade."); st = st or dict(day=None)
        if st.get("last") or st.get("sent") or st.get("holds"): patient(lambda: finish_close(ex, st, save)); say("Its trade is closed."); rebase(ex)      # without an order of its own there is nothing of it to close, and any trade there is somebody else's
        os.remove(path(n)) if os.path.exists(path(n)) else None; raise
    finally: LABEL = ""
    os.remove(path(n)); return before - patient(ex.equity)

def main(a):
    if a == "loop":
        import signal as signals; signals.signal(signals.SIGTERM, lambda *_: sys.exit(0))      # a server that stops it lets it tidy up first
        awake(); say("Running. Leave this window open. Press Ctrl+C to stop.")
        last = 0
        try:
            while True: once(); last = alive(last); time.sleep(900)
        except KeyboardInterrupt:
            None if part_time() else phone("", quiet_id(), "DELETE"); say("Stopped by you. Nothing watches the trade until it is started again.")
    elif a == "setup": setup()
    elif a == "quiet": phone("", quiet_id(), "DELETE")            # stopped on purpose, so no warning that it went silent
    elif a == "test":
        ex, name, _ = account()
        if ex.real and input("This sends four REAL orders of about $10 or less each, and costs a few cents. Type TEST to go on: ").strip() != "TEST": return False
        p = lock()
        try:
            if (read(name) or {}).get("holds"): raise Halt("the bot is in a trade. Run the test when it is in cash")
            cost = order_test(ex); say(f"The {'account' if ex.real else 'pretend account'} works. All four orders were filled and read back. The test cost ${max(cost, 0):.3f}."); rebase(ex); return True
        finally: unlock(p)
    elif a == "rehearse":
        import signal as signals; signals.signal(signals.SIGTERM, lambda *_: sys.exit(1))
        ex, name, _ = account(); st = read(name, {})
        if holding(st) or st.get("halted") or os.path.exists(path("STOP")): raise Halt("the bot is in a trade or stopped. Rehearse when it is in cash and running")
        if ex.real and input(f"This sends REAL orders with the whole ${ex.equity():,.2f}, at up to 4 times, for a minute or two. It costs about 1.5% (${ex.equity() * .015:,.2f}), a little more or less as the price moves. Type REHEARSE to go on: ").strip() != "REHEARSE": return False
        p = lock()
        try:
            tidy(ex)
            if ex.position(): raise Halt("the account already holds a trade")
            cost = rehearse(ex); rebase(ex); tell("The rehearsal went right: opened, cut twice, turned to a short, cut and closed. The account is in cash."); say(f"It cost ${cost:,.2f}."); return True
        except (Stop, Halt, Refused):
            if os.path.exists(path(play_file(ex))): tell("The rehearsal's trade is NOT closed yet. It goes on trying by itself. You can also close it in MEXC's app.")
            raise
        finally: unlock(p)
    elif a == "resume":
        ex, name, _ = account(); st = read(name, {}); have = ex.position()
        if have: say(f"The account still holds {have:g} contracts. Close that trade first (type close, or use the app), then resume."); return
        if st: st.update(halted=None, told=None, last=None, size=0.0, holds=0.0, goal=0.0, pending=False, joined=False, day=None); [st.pop(x, None) for x in ("skip", "odd", "closing", "seen_close", "decided")]; write(name, st)
        if os.path.exists(path("STOP")): os.remove(path("STOP"))
        say("Ready again. It waits for the next new trade.")
    elif a == "keys":
        import getpass
        say("Create the key in MEXC with futures reading and futures orders only. Never allow withdrawals."); k = getpass.getpass("Access key (hidden): ").strip(); s = getpass.getpass("Secret key (hidden): ").strip()
        write("keys.json", {"key": k, "secret": s})
        try: os.chmod(path("keys.json"), 0o600)
        except OSError: pass
        say("Saved in keys.json on this computer. Never share that file.")
    elif a == "check":
        checklist()
    elif a == "status":
        ex, name, _ = account(); st = read(name, {}); say(f"{'REAL' if ex.real else 'Pretend'} account ${ex.equity():,.2f}. Position {ex.position():g} contracts. {versus(ex)} {('Stopped: ' + st['halted']) if st.get('halted') else ''}")
    elif a == "close":
        ex, name, _ = account()
        if ex.real and input("This closes your REAL trade. Type CLOSE to go on: ").strip() != "CLOSE": return
        p = lock()
        st = read(name, {}) or dict(day=None); st.update(goal=0.0, size=0.0, closing=True); write(name, st); open(path("STOP"), "w").close()      # written down first, so nothing can open the trade again
        try: tidy(ex); finish_close(ex, st, lambda: write(name, st)); say("Closed. It stays out until you type resume.")
        except (Stop, Halt, Refused) as e: say(f"NOT CLOSED YET: {e}. The bot goes on trying by itself, and tells you when it is done. You can also close it by hand in MEXC's app.")
        finally: unlock(p)
    elif a == "run": once()
    else: print(__doc__)

if __name__ == "__main__":
    try: main(sys.argv[1] if len(sys.argv) > 1 else "run")
    except (Stop, Halt, Refused) as e: say(str(e)); sys.exit(1)
    except (KeyboardInterrupt, EOFError): sys.exit(1)

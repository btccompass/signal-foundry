"""Follows the Signal Foundry long-term plan on MEXC. It has two versions, and each needs its own MEXC sub-account:

  long15   up to 1.5x: holds Bitcoin, and borrows to hold half as much again while the price is above its 50-day average
  long     normal: the same plan without the extra half. It never borrows

It starts with PRETEND money. It uses MEXC's real prices, fees and funding, but sends no orders.
The holding itself is ordinary Bitcoin, which costs nothing to keep. The extra half is a Bitcoin-backed futures contract (BTC_USD, $100 each).
After the main sell, a quarter of the cash is short with BTC_USDT futures. The page decides everything. This file only makes the account match it.

  python hold_bot.py setup | run | loop | status | keys | check | test | resume | close
It needs mexc_bot.py in the same folder: messages, files and the futures signing are shared. Python 3.9 or newer and nothing else.
"""
import hashlib, hmac, json, math, os, secrets, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
import mexc_bot as B
from mexc_bot import Halt, Refused, Stop

PLAN = "https://btccompass.github.io/signal-foundry/data/plan.json"
NAMES = dict(long15="Deltron Plus", long="Deltron")
PAIR, COIN, PERP = "BTCUSDT", "BTC_USD", "BTC_USDT"
SPOT_FEE = .0005                        # MEXC's fee for an instant spot order, checked 28 December 2026
EXTRA, SHORT = .5, .25                  # the extra half, and the share of the cash that goes short after the main sell
FACE = 100.0                            # dollars in one BTC_USD contract
STOP_LOSS = 1.2                         # the short ends when a day closes this far above its start
DUST = 5.0                              # dollars. Less than this is left alone
LEAST = dict(long15=250.0, long=50.0)   # dollars an account needs. Under $200 the extra half is less than one contract
STEPS = 14                              # orders and transfers in one check at most. The next check goes on
SETTINGS = dict(real_money="no", country_i_am_in="", start_money=1000, phone_alerts="", version="", name="")

down = lambda x, n: math.floor(x * 10 ** n + 1e-9) / 10 ** n
usd = lambda A, mid: (A["btc"] + A["fbtc"]) * mid + A["usdt"] + A["fusdt"]

# ---------- MEXC: the spot side has its own address, signing and error form ----------
SPOT_PLAIN = {602: "the secret key is wrong", 700002: "the secret key is wrong", 10072: "the key is wrong or has expired", 700001: "the key is wrong or has expired", 700006: "the key is linked to another internet address than this computer's", 700007: "the key may not do this. It needs spot account reading, spot trading and transfers",
              401: "the key may not do this", 30020: "the key may not trade BTC/USDT. Add that pair to the key", 10101: "not enough money in the wallet", 30004: "not enough money in the wallet", 10211: "MEXC does not allow this transfer", 60005: "MEXC has restricted this account"}
SPOT_BUSY = (429, 500, 503, 504, 10200, 10201, 10202, 10219, 20002, 700003, 730000)
def spot_http(method, url, headers=None):
    q = urllib.request.Request(url, method=method, headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(q, timeout=15) as r: j = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        t = e.read().decode(errors="replace")[:300]
        try: j = json.loads(t)
        except ValueError: j = None
        if not isinstance(j, dict) or j.get("code") in (None, 0, 200) or e.code >= 500 or e.code in (418, 429):
            if e.code in (403, 451): raise Halt(f"MEXC refused the connection ({e.code}). It does this in countries it does not serve")
            raise Stop(f"the server answered {e.code}: {t[:120]}")
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError, OSError) as e: raise Stop(f"no usable answer from {urllib.parse.urlparse(url).netloc}: {str(e)[:80]}")
    if isinstance(j, dict) and j.get("code") not in (None, 0, 200):
        c = j["code"]
        if c in SPOT_BUSY: raise Stop(f"MEXC is busy ({c}: {j.get('msg')})")
        raise Refused(f"{c}: {SPOT_PLAIN.get(c) or j.get('msg') or 'no reason given'}")
    return j

class Prices(B.Market):
    """Public prices. No keys."""
    def spot(s):
        j = spot_http("GET", f"{s.api}/api/v3/ticker/bookTicker?symbol={PAIR}"); b, a = float(j["bidPrice"]), float(j["askPrice"]); fb, fa = s.quote()
        if not 0 < b <= a < b * 1.005 or abs((b + a) / (fb + fa) - 1) > .02: raise Stop(f"the price looks wrong ({b} / {a}, futures {fb} / {fa})")
        return b, a
    def futures(s, sym):
        """Size, step and best prices of one contract."""
        d = s.public(f"detail?symbol={sym}"); d = next(x for x in d if x["symbol"] == sym) if isinstance(d, list) else d; q = s.public(f"ticker?symbol={sym}"); q = next(x for x in q if x["symbol"] == sym) if isinstance(q, list) else q; b, a = float(q["bid1"]), float(q["ask1"])
        if d.get("state") != 0: raise Stop(f"MEXC has paused {sym}")
        if not d.get("apiAllowed", True): raise Halt(f"MEXC has switched off automated trading for {sym}")
        if not 0 < b <= a < b * 1.005: raise Stop(f"the {sym} price looks wrong ({b} / {a})")
        if sym == COIN and float(d["contractSize"]) != FACE: raise Halt(f"a {COIN} contract is no longer ${FACE:.0f}")
        return dict(size=float(d["contractSize"]), tick=float(d["priceUnit"]), bid=b, ask=a)

class Real(Prices):
    real, wait = True, 2.0
    def __init__(s, key, secret, api=B.API): super().__init__(api); s.key, s.secret, s.fut = key, secret, B.Real(key, secret, api)
    def sp(s, method, p, **x):
        if s.fut.off is None: s.fut.off = s.clock()
        x = {**x, "recvWindow": 20000, "timestamp": int(time.time() * 1000 + s.fut.off)}; q = urllib.parse.urlencode(x); sign = hmac.new(s.secret.encode(), q.encode(), hashlib.sha256).hexdigest()
        return spot_http(method, f"{s.api}/api/v3/{p}?{q}&signature={sign}", {"X-MEXC-APIKEY": s.key})
    def ready(s): s.fut.ready()
    def look(s):
        """What the account really holds: both wallets, the extra half (`ci` contracts) and the short (`cs` contracts)."""
        w = {x["asset"]: float(x["free"]) + float(x["locked"]) for x in s.sp("GET", "account")["balances"]}; f = {x["currency"]: x for x in s.fut.private("GET", "account/assets")}; g = lambda c, k: float((f.get(c) or {}).get(k) or 0); ci = cs = 0
        for x in s.fut.private("GET", "position/open_positions") or []:
            v = float(x["holdVol"])
            if not v or x.get("state") == 3: continue
            if x["openType"] != 2: raise Halt("an open trade is isolated, not cross. Close it, or change it to cross")
            if x["symbol"] == COIN and x["positionType"] == 1: ci += v
            elif x["symbol"] == PERP and x["positionType"] == 2: cs += v
            else: raise Halt(f"there is another trade open ({x['symbol']}). Use a separate account for this bot")
        return dict(usdt=w.get("USDT", 0.0), btc=w.get("BTC", 0.0), fusdt=g("USDT", "equity"), fbtc=g("BTC", "equity"), free_usdt=g("USDT", "availableBalance"), free_btc=g("BTC", "availableBalance"), open_btc=g("BTC", "unrealized"), open_usdt=g("USDT", "unrealized"), ci=ci, cs=cs)
    def trade(s, buy, qty, price, tag): s.sp("POST", "order", symbol=PAIR, side="BUY" if buy else "SELL", type="IMMEDIATE_OR_CANCEL", quantity=f"{qty:.6f}", price=f"{price:.2f}", newClientOrderId=tag)
    def traded(s, tag):
        """Bitcoin filled by a spot order. None while that is not known, or if MEXC does not find it."""
        s.live = False
        try: d = s.sp("GET", "order", symbol=PAIR, origClientOrderId=tag)
        except Refused as e:
            if str(e).startswith(("-2013", "-2011", "22222")): return None
            raise Stop(f"MEXC would not say what became of the last order ({e})")
        s.live = d.get("status") in ("NEW", "PARTIALLY_FILLED"); return float(d["executedQty"]) if d.get("status") in ("FILLED", "CANCELED", "PARTIALLY_CANCELED") else None
    def contract_order(s, sym, side, vol, price, tag): s.fut.private("POST", "order/create", dict(symbol=sym, price=price, vol=int(vol), leverage=B.LEVERAGE, side=side, type=3, openType=2, positionMode=1, externalOid=tag))
    def contract_fate(s, sym, tag):
        s.live = False
        try: d = s.fut.private("GET", f"order/external/{sym}/{tag}")
        except Refused as e:
            if str(e).startswith("2040") or "not exist" in str(e).lower(): return None
            raise Stop(f"MEXC would not say what became of the last order ({e})")
        s.live = bool(d) and int(d["state"]) not in (3, 4, 5); return float(d["dealVol"]) if d and int(d["state"]) in (3, 4, 5) else None
    def move(s, coin, amount, to_futures): s.sp("POST", "capital/transfer", fromAccountType="SPOT" if to_futures else "FUTURES", toAccountType="FUTURES" if to_futures else "SPOT", asset=coin, amount=f"{amount:.8f}".rstrip("0").rstrip("."))

class Pretend(Prices):
    """The same steps with pretend money, at MEXC's real prices, fees and funding."""
    real, wait = False, 0.0
    def __init__(s, start, api=B.API): super().__init__(api); s.a = B.read("pretend.json") or dict(usdt=float(start), btc=0.0, fusdt=0.0, fbtc=0.0, ci=0, cs=0, pi=0.0, ps=0.0, paid=int(time.time() * 1000), fees=0.0, funding=0.0, last=None)
    def save(s): B.write("pretend.json", s.a)
    def funds(s, sym, after): d = s.public(f"funding_rate/history?symbol={sym}&page_num=1&page_size=100"); return sorted((int(x["settleTime"]), float(x["fundingRate"])) for x in d["resultList"] if int(x["settleTime"]) > after)
    def ready(s):
        a = s.a; to = a["paid"]
        if a["ci"]:
            for t, r in s.funds(COIN, a["paid"]): p = s.futures(COIN)["bid"]; c = a["ci"] * FACE / p * r; a["fbtc"] -= c; a["funding"] += c * p; to = max(to, t)
        if a["cs"]:
            for t, r in s.funds(PERP, a["paid"]): c = a["cs"] * 1e-4 * s.futures(PERP)["bid"] * r; a["fusdt"] += c; a["funding"] -= c; to = max(to, t)
        a["paid"] = to if a["ci"] or a["cs"] else int(time.time() * 1000); s.save()
    def look(s):
        a = s.a; ub = a["ci"] * FACE * (1 / a["pi"] - 1 / s.futures(COIN)["bid"]) if a["ci"] else 0.0; uu = a["cs"] * 1e-4 * (a["ps"] - s.futures(PERP)["ask"]) if a["cs"] else 0.0; fb, fu = a["fbtc"] + ub, a["fusdt"] + uu
        mb = a["ci"] * FACE / a["pi"] / B.LEVERAGE if a["ci"] else 0.0; mu = a["cs"] * 1e-4 * a["ps"] / B.LEVERAGE if a["cs"] else 0.0
        return dict(usdt=a["usdt"], btc=a["btc"], fusdt=fu, fbtc=fb, free_usdt=max(0.0, min(a["fusdt"], fu) - mu), free_btc=max(0.0, min(a["fbtc"], fb) - mb), open_btc=ub, open_usdt=uu, ci=a["ci"], cs=a["cs"])
    def trade(s, buy, qty, price, tag):
        b, k = s.spot(); a = s.a; p = k if buy else b; d = qty * p; f = d * SPOT_FEE
        if buy and d + f > a["usdt"] + 1e-9 or not buy and qty > a["btc"] + 1e-12: raise Refused("30004: not enough money in the wallet")
        a["usdt"] += -d - f if buy else d - f; a["btc"] += qty if buy else -qty; a["fees"] += f; a["last"] = [tag, qty]; s.save()
    def traded(s, tag): x = s.a["last"]; return float(x[1]) if x and x[0] == tag else 0.0
    def contract_order(s, sym, side, vol, price, tag):
        a = s.a; q = s.futures(sym)
        if sym == COIN:
            p = q["ask"] if side == 1 else q["bid"]; f = vol * FACE / p * B.FEE
            if side == 1: n = a["ci"] + vol; a["pi"] = n / ((a["ci"] / a["pi"] if a["ci"] else 0) + vol / p); a["ci"] = n
            else: a["fbtc"] += vol * FACE * (1 / a["pi"] - 1 / p); a["ci"] -= vol
            a["fbtc"] -= f; a["fees"] += f * p
        else:
            p = q["bid"] if side == 3 else q["ask"]; f = vol * 1e-4 * p * B.FEE
            if side == 3: a["ps"] = (a["ps"] * a["cs"] + p * vol) / (a["cs"] + vol); a["cs"] += vol
            else: a["fusdt"] += vol * 1e-4 * (a["ps"] - p); a["cs"] -= vol
            a["fusdt"] -= f; a["fees"] += f
        a["last"] = [tag, vol]; s.save()
    def contract_fate(s, sym, tag): return s.traded(tag)
    def move(s, coin, amount, to_futures): a = s.a; x, y = ("usdt", "fusdt") if coin == "USDT" else ("btc", "fbtc"); x, y = (x, y) if to_futures else (y, x); a[x] -= amount; a[y] += amount; s.save()

# ---------- what the page says ----------
OUT = dict(own=False, half=False, short=False, extra=False)
def signal(now, version, get=None):
    try: p = (get or (lambda: B.http("GET", f"{PLAN}?t={int(now.timestamp())}")))()
    except Halt: raise Stop("the page refused the connection")
    try:
        day = datetime.strptime(p["as_of"], "%Y-%m-%d").date(); votes = datetime.strptime(p["compass"]["as_of"], "%Y-%m-%d").date(); own, price = p["position"]["owns"], float(p["price"])
        w = dict(own=own, half=bool(own and p["trim"]["now"]), short=bool(not own and p["short"]["now"]), extra=bool(own and not p["trim"]["now"] and p["extra"]["on"] and version == "long15"))
    except (KeyError, TypeError, ValueError): raise Stop("the page's data has a form this bot does not know")
    if type(own) is not bool or not price > 0: raise Stop("the page's answer does not make sense")
    if day != (now - timedelta(days=1)).date(): raise Stop(f"the page's last answer is for {p['as_of']}, not for the day that just ended")
    if (day - votes).days > 1: raise Stop("the 17 indicators are more than a day behind the price")
    return dict(day=p["as_of"], want=w, price=price)

def words(w): return "Bitcoin with the extra half" if w["extra"] else "half in Bitcoin and half in cash" if w["half"] else "all in Bitcoin" if w["own"] else "cash, with a quarter of it betting on a fall" if w["short"] else "all in cash"

# ---------- one order or transfer at a time ----------
coins = lambda A: A["btc"] + A["fbtc"] - A["open_btc"]          # Bitcoin in both wallets, without the profit or loss of an open trade
money = lambda A: A["usdt"] + A["fusdt"] - A["open_usdt"]
snap = lambda A: dict(ci=A["ci"], cs=A["cs"], coins=coins(A), money=money(A))
def odd(A, seen):
    """What does not fit with the last confirmed state of the account. More money is never odd, because the owner may add some."""
    if A["ci"] != seen["ci"] or A["cs"] != seen["cs"]: return f"the account shows {A['ci']:g} and {A['cs']:g} futures contracts, and the bot left {seen['ci']:g} and {seen['cs']:g}"
    if coins(A) < seen["coins"] * .985 - 2e-5: return "Bitcoin seems to have left the account"
    if money(A) < seen["money"] * .985 - 1.5: return "money seems to have left the account"

def steady(ex, wait, tries=12):
    """The account once it has read the same three times in a row. None if it never does."""
    old = []; same = lambda x, y: x["ci"] == y["ci"] and x["cs"] == y["cs"] and abs(coins(x) - coins(y)) < max(2e-6, .001 * coins(x) * (x["ci"] > 0)) and abs(money(x) - money(y)) < max(.02, .001 * money(x) * (x["cs"] > 0)) and abs(x["btc"] - y["btc"]) < 2e-6 and abs(x["usdt"] - y["usdt"]) < .02
    for _ in range(tries):
        old = (old + [ex.look()])[-3:]
        if len(old) == 3 and same(old[0], old[1]) and same(old[1], old[2]): return old[2]
        time.sleep(wait)

def look(ex, st, save, mid):
    """The account, believed only when it fits with what the last confirmed order left. One old or empty answer must never cause a second order, a false "all done" or a false alarm."""
    for _ in range(5):
        A = ex.look(); why = odd(A, st["seen"]) if st.get("seen") else None
        q = st.get("seen")
        if not why and q and (coins(A) > q["coins"] * 1.003 + 2e-5 or money(A) > q["money"] * 1.003 + 1):      # more than before: a deposit, or one wallet that is a moment behind the other
            A = steady(ex, ex.wait * 2)
            if not A: raise Stop("the account does not give a clear answer yet")
            why = odd(A, q)
            if not why: st.pop("odd", None); st["seen"] = dict(snap(A), base=q.get("base") or q); save(); return A
        if not why: st.pop("odd", None); st["seen"] = dict(snap(A), **({"base": q["base"]} if q and q.get("base") else {})); return A
        time.sleep(ex.wait * 2)
    first = st.setdefault("odd", time.time()); save(); seen = st["seen"]
    if time.time() - first >= B.GONE:
        A = steady(ex, ex.wait * 2)
        if A and (st.get("closing") or seen.get("base") and not odd(A, seen["base"]) or A["ci"] == seen["ci"] and A["cs"] == seen["cs"] and coins(A) * mid + money(A) >= (seen["coins"] * mid + seen["money"]) * .985 - 1.5):      # nothing has left: one coin was only changed for the other
            st.pop("odd"); st["seen"] = snap(A); save(); return A
    if time.time() - first >= 1500: raise Halt(f"{why}. It was changed by hand or liquidated. If that was you, type resume")
    raise Stop(f"{why}. It looks again before doing anything")

def resolve(ex, st, save):
    """Finds out what became of the last order or transfer, and waits until both wallets show it. Nothing new is sent before that, even after a crash."""
    o = st.get("last")
    if not o: return
    def done(A):
        st["seen"] = snap(A); st["last"] = None
        if o["kind"] == "futures": k = "coins" if o["sym"] == COIN else "money"; st["seen"][k] -= o["loss"]      # the wallet may show the fee and a loss a moment later
        save()
    def shown(A, f):
        """Both sides of the order or transfer are in the account. `f` is how much MEXC says was filled."""
        change = (A[o["key"]] - o["before"]) * o["way"]; near = max(o["qty"] * .003, 1.5e-6 if o["kind"] != "futures" else 1e-6)
        if o["kind"] == "move": return change >= o["qty"] - near and (A["f" + o["key"]] - A["open_" + o["key"]] - o["other"]) * -o["way"] >= o["qty"] * .97 - 1e-5
        return f is not None and abs(change - f) <= near, (o["kind"] == "futures" or (o["cash"] - A["usdt"]) * o["way"] >= (f or 0) * o["price"] * .98 - .02)
    whole = lambda x: x if isinstance(x, bool) else all(x)
    for _ in range(12):
        A = ex.look(); age = time.time() - o["time"]; f = None if o["kind"] == "move" or age > B.FORGET else ex.traded(o["tag"]) if o["kind"] == "spot" else ex.contract_fate(o["sym"], o["tag"])
        if whole(shown(A, f)):
            A = steady(ex, ex.wait, 6)                     # once more, so that no wallet is a moment behind
            if A and whole(shown(A, f)): return done(A)
        if age >= B.GONE and not (o["kind"] != "move" and o["way"] == 1 and getattr(ex, "live", False)): break      # a purchase MEXC still has open is waited for, or it could happen twice. A sale never holds up the way out
        time.sleep(ex.wait)
    else: raise Stop("the last order is not settled in the account yet. Nothing more is sent now, and the next check looks again")
    A = steady(ex, ex.wait * 2); q = st.get("seen")          # after ten minutes nothing can still be on its way, so what the account shows three times in a row is what there is
    if A and f is not None and (o["kind"] == "futures" and not whole(shown(A, f)) or not any(shown(A, f))):      # but MEXC says it was filled, and the account does not show it: sending it again could double the trade
        if time.time() - o["time"] > 1800: raise Halt("MEXC says the last order was filled, but the account does not show it. Look in the app, then type resume")
        raise Stop("MEXC says the last order was filled, but the account does not show it yet. Nothing more is sent now")
    if A and (not q or coins(A) * o["mid"] + money(A) >= (q["coins"] * o["mid"] + q["money"]) * .9 - 3 - o.get("loss", 0) * (o["mid"] if o.get("sym") == COIN else 1)): return done(A)
    if time.time() - o["time"] > 1800 and A: raise Halt("money seems to have left the account while an order was on its way. If that was you, type resume")
    raise Stop("the account does not give a clear answer yet. Nothing more is sent now, and the next check looks again")

def send(ex, st, save, act, what, **o):
    """Writes the order down first, then sends it. A refusal clears it. No answer leaves it for `resolve`."""
    tag = secrets.token_hex(12); b, a = ex.spot(); st["last"] = dict(o, tag=tag, time=time.time(), mid=(a + b) / 2); save()
    try: act(tag); B.say(what + ("" if ex.real else " (pretend)")); B.record(st, ex, what, o["qty"], o.get("price", ""))
    except Stop as e: B.say(f"No clear answer, so checking the account: {e}")
    except Refused as e:
        st["last"] = None; save()
        if str(e).startswith("7008") and o.get("way") == 1 and o["kind"] == "futures":      # the rest is under MEXC's smallest order, so the trade is close enough
            if o["sym"] == COIN: st["more"] = o["before"]
            else: st["bet"]["n"] = o["before"]
            save(); return
        raise Stop(f"MEXC refused: {what.lower()} ({e})")

def spot(ex, st, save, A, buy, qty, name):
    b, a = ex.spot(); price = math.ceil(a * (1 + B.REACH) * 100) / 100 if buy else math.floor(b * (1 - B.REACH) * 100) / 100
    qty = down(min(qty, A["usdt"] / (price * (1 + SPOT_FEE))) if buy else min(qty, A["btc"]), 6)
    if qty * b < 1.5: return False
    send(ex, st, save, lambda t: ex.trade(buy, qty, price, t), f"{name} {qty:.6f} BTC at about ${a if buy else b:,.0f}", kind="spot", key="btc", cash=A["usdt"], before=A["btc"], way=1 if buy else -1, qty=qty, price=price); return True

def contracts(ex, st, save, A, sym, side, vol, name):
    q = ex.futures(sym); up = side in (1, 2); t = q["tick"]; price = round(math.ceil(q["ask"] * (1 + B.REACH) / t) * t if up else math.floor(q["bid"] * (1 - B.REACH) / t) * t, 8); key = "ci" if sym == COIN else "cs"
    lost = max(0.0, -A["open_btc" if sym == COIN else "open_usdt"]) + vol * .002 * (FACE / q["bid"] if sym == COIN else q["size"] * q["bid"]) if side in (2, 4) else vol * .002 * (FACE / q["bid"] if sym == COIN else q["size"] * q["bid"])      # a closed trade's loss and the fee leave the wallet, and that is not odd
    send(ex, st, save, lambda g: ex.contract_order(sym, side, vol, price, g), f"{name}: {vol:.0f} contracts at about ${q['ask'] if up else q['bid']:,.0f}", kind="futures", sym=sym, loss=lost, key=key, before=A[key], way=1 if side in (1, 3) else -1, qty=vol, price=price)

def move(ex, st, save, A, coin, amount, to_futures):
    key = "usdt" if coin == "USDT" else "btc"; amount = down(min(amount, A[key] if to_futures else A["free_" + key]), 2 if coin == "USDT" else 6)
    if amount <= 0: raise Stop(f"the {coin} in the futures wallet is not free yet")
    send(ex, st, save, lambda t: ex.move(coin, amount, to_futures), f"Move {amount:g} {coin} to the {'futures' if to_futures else 'spot'} wallet", kind="move", key=key, other=A["f" + key] - A["open_" + key], before=A[key], way=-1 if to_futures else 1, qty=amount)

def step(ex, st, save):
    """The next single thing that brings the account closer to the plan. False when nothing is left to do."""
    W = st["want"]; b, a = ex.spot(); mid = (b + a) / 2; A = look(ex, st, save, mid); all_ = A["btc"] + A["fbtc"]
    if A["cs"] and not W["short"]: contracts(ex, st, save, A, PERP, 2, A["cs"], "Close the short"); return True
    if A["ci"] and not W["extra"]: contracts(ex, st, save, A, COIN, 4, A["ci"], "Remove the extra half"); return True
    if W["extra"] and st.get("more") is not None and A["ci"] > st["more"]: contracts(ex, st, save, A, COIN, 4, A["ci"] - st["more"], "Remove what is too much"); return True
    if W["short"] and st.get("bet") and (A["cs"] - st["bet"]["n"]) * 1e-4 * mid > DUST: contracts(ex, st, save, A, PERP, 2, A["cs"] - st["bet"]["n"], "Close what is too much"); return True
    if A["fusdt"] > 1 and not W["short"] and not A["cs"]: move(ex, st, save, A, "USDT", A["fusdt"], False); return True
    if not W["own"] or W["half"]:
        if W["half"] and st.get("keep") is None: st["keep"] = all_ / 2 if all_ * mid > DUST else usd(A, mid) / 2 / mid; save()
        keep = st["keep"] if W["half"] else 0.0; over = all_ - keep
        if over * mid > DUST:
            if A["btc"] < over - 2e-6 and A["fbtc"] * mid > 1: move(ex, st, save, A, "BTC", over - A["btc"], False); return True
            return spot(ex, st, save, A, False, over, "Sell half of the Bitcoin:" if W["half"] else "Sell")
        if -over * mid > max(DUST, .01 * keep * mid) and st["pending"]: return spot(ex, st, save, A, True, -over, "Buy")
        if W["short"] and not A["cs"] or W["short"] and st.get("bet") and A["cs"] < st["bet"]["n"]:
            if not st.get("bet"): d = (A["usdt"] + A["fusdt"]) * SHORT; q = ex.futures(PERP); st["bet"] = dict(usd=d, n=math.floor(d / (q["bid"] * q["size"]) + 1e-9), price=q["bid"]); save()
            if st["bet"]["n"] < 1: return False
            if A["fusdt"] < st["bet"]["usd"] * .97 and not A["cs"]: move(ex, st, save, A, "USDT", st["bet"]["usd"] - A["fusdt"], True); return True
            contracts(ex, st, save, A, PERP, 3, st["bet"]["n"] - A["cs"], "Bet on a fall"); return True
        return False
    if A["usdt"] > DUST: return spot(ex, st, save, A, True, math.inf, "Buy")
    if W["extra"]:
        if st.get("more") is None: st["more"] = math.floor(usd(A, mid) * EXTRA / FACE + 1e-9); save()
        if A["ci"] < st["more"]:
            if A["btc"] * mid > DUST: move(ex, st, save, A, "BTC", A["btc"], True); return True
            contracts(ex, st, save, A, COIN, 1, st["more"] - A["ci"], "Add the extra half"); return True
    return False

def settle(ex, st, save):
    for _ in range(STEPS):
        resolve(ex, st, save)
        if step(ex, st, save): continue
        time.sleep(ex.wait)
        if not step(ex, st, save): break                   # nothing left to do, and a second look agrees
    else: resolve(ex, st, save); raise Stop("it is only partly done. The next check goes on")
    st["pending"] = False; save()

# ---------- one check ----------
yesterday = lambda now: (now - timedelta(days=1)).strftime("%Y-%m-%d")
adds = lambda w, old: w["own"] and not old["own"] or w["extra"] and not old["extra"] or w["short"] and not old["short"] or old["own"] and old["half"] and w["own"] and not w["half"]
selling = lambda d: d.year % 4 == 1 and d.month >= 10 or d.year % 4 == 2 and d.month == 1 and d.day <= 5      # the only time the plan sells everything
def emergency(ex, st, now, save):
    """The page has given no answer for hours. The extra half always comes off when a day closes below the 50-day average, and the bet on a fall ends when a day
    closes 20% above its start, so that much is decided here. It never touches the Bitcoin itself."""
    W = st["want"]
    if not (W["extra"] or W["short"] and st.get("bet")) or now.hour < B.LATE: return False
    try: c = ex.closes(now, 50)
    except (Stop, Halt, Refused, KeyError, TypeError, ValueError) as e: B.say(f"The emergency exit could not read past prices: {str(e)[:80]}"); return False
    if W["extra"] and c[-1] / (sum(c) / len(c)) - 1 > -B.NEAR or W["short"] and c[-1] < st["bet"].get("price", math.inf) * STOP_LOSS: return False
    st.update(want=dict(W, extra=False, short=False), skip_extra=W["extra"], skip_short=W["short"], pending=True, day=yesterday(now)); save()
    B.tell("Emergency exit: the page is not answering, and " + ("the price closed below its 50-day average, so the extra half is coming off. The Bitcoin itself is kept." if W["extra"] else "the price rose 20%, so the bet on a fall is being closed.")); settle(ex, st, save); return True

def check(ex, st, now, save, version, start=None, get=None):
    """Makes the account match the page. `st` is what the bot remembers between checks."""
    if st.get("halted"): raise Halt(st["halted"])
    ex.ready(); b, a = ex.spot(); mid = (b + a) / 2; A = ex.look() if not st or st["last"] else look(ex, st, save, mid)
    if not st:
        A = steady(ex, ex.wait * 2)
        if not A: raise Stop("the account does not give a clear answer yet")
        if A["ci"] or A["cs"]: raise Halt("the account already holds a futures trade. Close it before starting the bot")
        v = usd(A, mid)
        if start and v > start * 1.05: raise Halt(f"the account holds ${v:,.0f}, more than the ${start:,.0f} in settings.json. Move the rest out, or change the setting")
        if v < LEAST[version]: raise Halt(f"the account holds only ${v:,.2f}. This plan needs ${LEAST[version]:.0f} or more")
        st.update(version=version, want=None, pending=False, day=None, last=None, seen=snap(A), start=v); save()
    if st["version"] != version: raise Halt("the version was changed in settings.json. Each version needs its own folder and account")
    try: s = signal(now, version, get)
    except Stop:
        W = st["want"]
        if W and emergency(ex, st, now, save): return st
        if W and st["pending"]:                            # a decision that is half carried out is finished without the page. An old one is only finished on the way out
            if st["day"] == yesterday(now) or not W["own"] and not W["short"] or A["ci"] and not W["extra"] or A["cs"] and not W["short"]: settle(ex, st, save)
        raise
    w = s["want"]; first = st["want"] is None; far = abs(mid / s["price"] - 1) > .25; done = st.get("decided") == s["day"] and not st["pending"]
    if first: st.update(skip_extra=w["extra"], skip_short=w["short"])          # one that is already under way was entered at another price, so it waits for the next
    if not w["extra"]: st["skip_extra"] = False
    if not w["short"]: st["skip_short"] = False
    w = dict(w, extra=w["extra"] and not st.get("skip_extra"), short=w["short"] and not st.get("skip_short"))
    was = st["want"] or OUT; why = f"the price moved over 25% since the day ended (${s['price']:,.0f} to ${mid:,.0f})"
    if was["own"] and not w["own"] and not selling(now.date()):                                # the plan never sells everything at this time of the cycle, so one strange page is not enough
        if st.get("doubt") != yesterday(now - timedelta(days=1)) and st.get("doubt_ok") != s["day"]:
            if st.get("doubt") != s["day"]: st["doubt"] = s["day"]; save(); B.tell("The page suddenly says to sell everything, which the plan never does at this time. It waits for the page to say so for a second day.")
            w = dict(was, extra=False)
        else: st["doubt_ok"] = s["day"]
    elif w["own"]: st.pop("doubt", None)
    if done and w != was: w = dict(was, extra=was["extra"] and w["extra"], short=was["short"] and w["short"])      # one decision a day. Later the same day, only a borrowed part can still come off
    if far and adds(w, was):                               # a crash or a jump never blocks the way out, only new trades
        if not was["short"] or w["short"]:
            if st["pending"] and not was["own"] and not was["short"]: settle(ex, st, save)      # an exit that was interrupted is finished first
            raise Stop(why)
        w = dict(OUT)                                      # the bet on a fall is closed now, and buying waits a day
    if w != st["want"]:
        for k, n in (("half", "keep"), ("short", "bet"), ("extra", "more")):
            if w[k] and not was[k]: st[n] = None
        if first and w["half"]: st["keep"] = usd(A, mid) / 2 / mid      # what is already there may be the half that was kept
        st.update(want=w, pending=True, day=s["day"]); save()
        if not first or w["own"]: B.tell(f"New answer: {words(w)}.")
    if st["pending"] and st["day"] != s["day"] and not st["last"]:      # a borrowed part that is still waiting is worked out again from today's price and money
        if w["extra"] and not A["ci"]: st["more"] = None
        if w["short"] and not A["cs"]: st["bet"] = None
    st["day"] = s["day"]
    left = not w["own"] and (A["btc"] + A["fbtc"]) * mid > max(20, .01 * usd(A, mid))         # it should all have been sold, whatever the bot believes
    if st["pending"] or left or w["own"] and not w["half"] and A["usdt"] > 2 * DUST and not far:   # money added later is turned into Bitcoin too, while the plan holds
        st["pending"] = True; save(); settle(ex, st, save)
    st["decided"] = s["day"]; save(); return st

def report(st, why=None, now=None):
    """One message to the phone every day: nothing to do, did something, or a problem (`why`). Never an amount of money. It can never stop the bot."""
    try:
        if not settings()["phone_alerts"]: return
        now = now or datetime.now(timezone.utc); day = (now - timedelta(days=1)).strftime("%Y-%m-%d"); a = B.read("daily.json", {}); w = st.get("want") or OUT; has = words(w)
        if why is None:
            if a.get("done") == day or st.get("day") != day: return
            small = " The extra half is too small for one contract in this account." if w["extra"] and st.get("more") == 0 else ""
            t = (f"Nothing to do: it stays {has}." if has == a.get("has", words(OUT)) else f"Done: it is now {has}, and the account shows it.") + small; B.say(t)
            if B.phone(f"Daily check. {t}"): B.write("daily.json", {**a, "done": day, "has": has})
        else:
            if a.get("problem") == day or not st.get("pending") and (a.get("done") == day or now.hour < B.TALK and not st.get("halted")): return
            t = f"It is stopped and needs you: {why}." if st.get("halted") else f"It wants to change to {has}, but there is a problem: {why}. It keeps trying." if st.get("pending") else f"There is a problem, so nothing was done yet: {why}. It keeps trying."
            if B.phone(f"Daily check. {t}"): B.write("daily.json", {**a, "problem": day})
    except Exception as e: B.say(f"(the daily message failed: {type(e).__name__}: {str(e)[:60]})")

# ---------- running it ----------
def settings():
    c = {**SETTINGS, **(B.read("settings.json") or {})}
    if not c["version"]: c["version"] = os.path.basename(B.HERE).replace("bot-", "") if os.path.basename(B.HERE).replace("bot-", "") in NAMES else ""
    c["name"] = c["name"] or NAMES.get(c["version"], ""); return c
def account():
    c = settings()
    if c["version"] not in NAMES: raise Halt('write "version": "long15" or "long" in settings.json')
    if str(c["real_money"]).strip().lower() != "yes": return Pretend(float(c["start_money"])), "pretend_state.json", float(c["start_money"]), c["version"]
    here = str(c["country_i_am_in"]).strip().lower()
    if not here: raise Halt("write the country you are in now in settings.json")
    if here in B.BARRED: raise Halt(f"MEXC does not allow trading from {c['country_i_am_in']}. Leave real_money on \"no\" until you are somewhere it does")
    if B.place() in B.BARRED_CODES: raise Halt(f"this computer is in a country MEXC does not serve ({B.place()}), so no real orders are sent from it")
    return Real(*B.keys()), "state.json", float(c["start_money"]), c["version"]

def once():
    p = None; name = None; st = {}
    try:
        if os.path.exists(B.path("STOP")):
            name = "state.json" if str(settings()["real_money"]).lower() == "yes" else "pretend_state.json"; st = B.read(name, {})
            if st.get("closing"): p = B.lock(); ex, name, _, _ = account(); finish_close(ex, st, lambda: B.write(name, st)); B.tell("Closed. Everything is in cash, and it stays out until you type resume.")
            else: B.say("Stopped by the STOP file. It stays out until you type resume.")
            B.stopped(); return True
        p = B.lock(); ex, name, start, version = account(); st = B.read(name, {}); check(ex, st, datetime.now(timezone.utc), lambda: B.write(name, st), version, start)
        b, a = ex.spot(); B.say(f"{'REAL' if ex.real else 'Pretend'} account ${usd(ex.look(), (a + b) / 2):,.2f}. Holding: {words(st['want'])}."); B.fine(); report(st); return True
    except Stop as e: B.say(f"No trade this time: {e}."); B.trouble(e); report(st, e)
    except Refused as e: B.say(f"MEXC said no: {e}."); B.trouble(f"MEXC said no ({e})"); report(st, f"MEXC said no ({e})")
    except Exception as e:
        if not isinstance(e, Halt): B.say(f"Something unexpected: {type(e).__name__}: {str(e)[:120]}."); B.trouble(f"something unexpected ({type(e).__name__})"); report(st, f"something unexpected ({type(e).__name__})"); return
        if name and st and not st.get("halted") and "refused the connection" not in str(e): st["halted"] = str(e); B.write(name, st)
        if not st.get("halted"): a = B.read("alive.json", {}); news = time.time() - a.get("asked", 0) >= 86400; B.write("alive.json", {**a, "asked": time.time() if news else a["asked"]})
        else: news = not st.get("told"); st["told"] = True
        if name and st.get("halted"): B.write(name, st)
        (B.tell if news else B.say)(f"STOPPED, please look: {e}." + (" When it is fixed, run: resume" if st.get("halted") else ""))
        if st.get("halted") and not news: report(st, e)
    finally:
        if p: B.unlock(p)

def sure(ex):
    """What the account holds, once it has said the same for a while. MEXC sometimes shows nothing for a moment."""
    A = steady(ex, ex.wait)
    for _ in range(3):
        B.beat(); time.sleep(ex.wait * 2); C = steady(ex, ex.wait)
        if not A or not C or A["ci"] != C["ci"] or A["cs"] != C["cs"] or abs(coins(A) - coins(C)) > max(2e-6, .002 * coins(A)) or abs(money(A) - money(C)) > max(.02, .002 * money(A)): raise Stop("the account shows different things from one moment to the next")
    return A

def finish_close(ex, st, save):
    """Sells everything the account holds, also after a halt or an order that never settled."""
    o = st.get("last")
    if o:
        try: resolve(ex, st, save)
        except Halt: st["last"] = None; save()
        except Stop:
            if time.time() - o["time"] < B.GONE: raise
            st["last"] = None; save()
    if not st.get("seen_close"): A = sure(ex); st.update(seen=snap(A), seen_close=True)
    st.update(want=dict(OUT), pending=True, closing=True); save(); settle(ex, st, save); A = sure(ex); b, a = ex.spot()
    if A["ci"] or A["cs"] or (A["btc"] + A["fbtc"]) * a > 20: raise Stop("the account still shows Bitcoin or a trade")
    for x in ("closing", "seen_close"): st.pop(x, None)
    st.update(skip_extra=True, skip_short=True, halted=None, told=None); save()

def order_test(ex, version):
    """REAL money: every kind of order and transfer this version needs, as small as MEXC allows, each read back. Returns the cost in dollars."""
    st = dict(day="test", last=None, pending=True, want=dict(OUT)); save = lambda: B.write("order_test.json", st); A = ex.look()
    if A["ci"] or A["cs"]: raise Halt("a futures trade is open. Run the test before the bot starts")
    if A["usdt"] < (110 if version == "long15" else 30): raise Halt("the test needs more USDT in the spot wallet")
    b, a = ex.spot(); before = usd(A, (a + b) / 2); ok = lambda n: (resolve(ex, st, save), B.say(f"  {n}: right")); had = A["btc"]
    spot(ex, st, save, A, True, (60 if version == "long15" else 12) / a, "Buy"); ok("buy Bitcoin")
    if version == "long15":
        A = ex.look(); amount = A["btc"] - had; move(ex, st, save, A, "BTC", amount, True); ok("move Bitcoin to the futures wallet")
        contracts(ex, st, save, ex.look(), COIN, 1, 1, "Add the extra half"); ok("add an extra")
        A = ex.look(); contracts(ex, st, save, A, COIN, 4, A["ci"], "Remove the extra half"); ok("remove the extra")
        time.sleep(ex.wait); A = ex.look(); move(ex, st, save, A, "BTC", A["fbtc"], False); ok("move the Bitcoin back")
    A = ex.look(); spot(ex, st, save, A, False, A["btc"] - had, "Sell"); ok("sell Bitcoin")
    q = ex.futures(PERP); n = math.ceil(B.TEST / (q["bid"] * q["size"])); move(ex, st, save, ex.look(), "USDT", math.ceil(n * q["bid"] * q["size"] + 2), True); ok("move dollars to the futures wallet")
    contracts(ex, st, save, ex.look(), PERP, 3, n, "Bet on a fall"); ok("open a short"); A = ex.look(); contracts(ex, st, save, A, PERP, 2, A["cs"], "Close the short"); ok("close the short")
    time.sleep(ex.wait); A = ex.look(); move(ex, st, save, A, "USDT", A["fusdt"], False); ok("move the dollars back")
    A = ex.look()
    if A["ci"] or A["cs"]: raise Halt("a test trade is still open. Look at the account in MEXC's app")
    return before - usd(A, (a + b) / 2)

def checklist():
    ok = []; now = datetime.now(timezone.utc); ex = None; c = settings()
    def line(name, f):
        try: r = f(); B.say(f"  OK    {name}{': ' + r if r else ''}"); ok.append(True)
        except (Stop, Halt, Refused) as e: B.say(f"  STOP  {name}: {e}"); ok.append(False)
        except Exception as e: B.say(f"  STOP  {name}: {type(e).__name__} {str(e)[:80]}"); ok.append(False)
    def country():
        if B.place() in B.BARRED_CODES: raise Stop(f"this computer is in {B.place()}, which MEXC does not serve")
        return B.place() or "could not be told"
    def clock():
        g = Prices().clock()
        if abs(g) > 5000: raise Stop(f"this computer's clock is {g / 1000:.0f} seconds off")
        return f"clock {abs(g):.0f} ms apart"
    def money():
        A = ex.look(); b, a = ex.spot(); v = usd(A, (a + b) / 2)
        if v < LEAST[c["version"]]: raise Stop(f"only ${v:,.2f}. This plan needs ${LEAST[c['version']]:.0f} or more, in the spot wallet")
        return f"${v:,.2f}"
    def trades():
        A = ex.look()
        if A["ci"] or A["cs"]: raise Stop("a futures trade is open")
        return "none open"
    def pairs(): ex.sp("POST", "order/test", symbol=PAIR, side="BUY", type="LIMIT", quantity="0.001000", price=f"{ex.spot()[0] * .998:.2f}")
    B.say("Checking everything. Nothing is traded."); line("Country of this computer", country); line("MEXC answers", clock); line("Bitcoin price", lambda: f"${Prices().spot()[1]:,.0f}")
    if c["version"] == "long15": line("Contract for the extra half", lambda: (Prices().futures(COIN), "")[1])
    line("Contract for the bet on a fall", lambda: (Prices().futures(PERP), "")[1])
    if B.read("keys.json") or os.environ.get("MEXC_KEY"):
        ex = Real(*B.keys()); line("The key works for spot", lambda: (ex.sp("GET", "account"), "")[1]); line("The key works for futures", lambda: (ex.fut.private("GET", "account/assets"), "")[1]); line("The key may trade BTC/USDT", pairs); line("Account mode", lambda: (ex.ready(), "Hedge Mode, no other orders")[1]); line("Money", money); line("Futures trades", trades)
    line("Past prices for the emergency exit", lambda: f"{len(Prices().closes(now, 50))} days"); line("Today's answer from the page", lambda: words(signal(now, c["version"])["want"])); line("Phone messages", lambda: "set up" if c["phone_alerts"] else "off")
    B.say("Everything is ready." if all(ok) else "Not ready yet. Fix the lines that say STOP, then check again."); return all(ok)

def topic():
    """The phone channel the swing bot already uses on this computer, so one app shows all three."""
    p = os.path.join(os.path.dirname(B.HERE), "mexc-bot", "settings.json")
    try:
        with open(p, encoding="utf-8") as f: return json.load(f).get("phone_alerts") or ""
    except (OSError, ValueError): return ""

def setup():
    c = settings(); st = B.read("state.json", {}) or {}
    if str(c["real_money"]).lower() == "yes" and ((st.get("want") or OUT) != OUT or st.get("pending") or st.get("last")):
        print("\nThis bot holds REAL money for the plan, so nothing about the trading can be changed now. Only the phone messages can.\nTo change more, type close first.\n")
        if B.ask("Messages on your phone? Type yes or no:", lambda x: x.lower() in ("yes", "no")).lower() == "yes": c["phone_alerts"] = c["phone_alerts"] or topic() or "d-" + secrets.token_urlsafe(18); print(f"Subscribe in the ntfy app to: {c['phone_alerts']}")
        else: c["phone_alerts"] = ""
        B.write("settings.json", c); B.phone("Test: messages work."); return
    print(f"\nThis sets up: {c['name'] or "Deltron"}. You can run it again at any time.\n")
    if c["version"] not in NAMES: c["version"] = B.ask("Which version? Type long15 or long:", lambda x: x in NAMES); c["name"] = NAMES[c["version"]]
    real = B.ask("Pretend money or real money? Type pretend or real:", lambda x: x.lower() in ("pretend", "real")).lower() == "real"
    if real:
        c["country_i_am_in"] = B.ask("Which country are you in right now?", bool)
        if c["country_i_am_in"].strip().lower() in B.BARRED: print(f"\nMEXC does not allow trading from {c['country_i_am_in']}. The bot stays on pretend money."); real = False
    if not real: c["start_money"] = float(B.ask(f"How many dollars does it start with? ({LEAST[c['version']]:.0f} or more)", lambda x: x.replace(".", "", 1).isdigit() and float(x) >= LEAST[c["version"]], "Type a number, such as 1000."))
    c["real_money"] = "no"; c["phone_alerts"] = c["phone_alerts"] or topic()
    if not c["phone_alerts"] and B.ask("Messages on your phone every day and when something is wrong? They hold no amounts. Type yes or no:", lambda x: x.lower() in ("yes", "no")).lower() == "yes":
        c["phone_alerts"] = "d-" + secrets.token_urlsafe(18); print(f"\nInstall the free app ntfy, tap +, and subscribe to this exact name:\n   {c['phone_alerts']}\nKeep the name to yourself.\n"); B.write("settings.json", c); input("Press Enter when you have done that: ")
    B.write("settings.json", c)
    if c["phone_alerts"]: print("A test message was sent to your phone." if B.phone("Test: messages work.") else "The test message could not be sent.")
    if real:
        keys()
        while not checklist():
            x = B.ask("\nFix the lines that say STOP, then press Enter to check again. Type keys to enter the keys again, or no to leave it on pretend money:").lower()
            if x == "no": real = False; print("\nReal money stays off."); break
            if x == "keys": keys()
    if real:
        ex = Real(*B.keys()); b, a = ex.spot(); v = usd(ex.look(), (a + b) / 2); c["start_money"] = math.ceil(v * 100) / 100; w = signal(datetime.now(timezone.utc), c["version"])["want"]
        if w["own"]: print(f"\nThe plan holds Bitcoin now, so after the test the bot buys {'with half of' if w['half'] else 'with all of'} the money in this account straight away.")
        if B.ask(f"\nThe account holds ${v:,.2f}. Is that the right account, with only the money for this in it? Type YES to go on:") == "YES":
            c["real_money"] = "yes"; B.write("settings.json", c); passed = False
            try: passed = main("test") is True
            except (Stop, Halt, Refused) as e: print(f"\nThe order test did not finish: {e}.\nPlease look at this account in MEXC's app: a small test trade may still be open.")
            finally:
                if not passed: c["real_money"] = "no"; B.write("settings.json", c)
            if passed: print("\nReal money is ON.")
        if c["real_money"] == "no": print("\nReal money stays off.")
    if c["real_money"] == "no": print("\nIt runs with pretend money.")

def keys():
    import getpass
    B.say("The key needs: spot account reading, spot trading (BTC/USDT), transfers, futures reading and futures orders. Never allow withdrawals."); k = getpass.getpass("Access key (hidden): ").strip(); s = getpass.getpass("Secret key (hidden): ").strip(); B.write("keys.json", dict(key=k, secret=s))
    try: os.chmod(B.path("keys.json"), 0o600)
    except OSError: pass
    B.say("Saved in keys.json on this computer. Never share that file.")

def main(a):
    if a == "loop":
        import signal as signals; signals.signal(signals.SIGTERM, lambda *_: sys.exit(0)); B.say("Running."); last = 0; quick = 0; time.sleep(20 if settings()["version"] == "long15" else 40)      # the three bots share one address, so they do not all ask MEXC at the same second
        try:
            while True: ok = once(); last = B.alive(last); quick = 0 if ok else quick + 1; time.sleep(120 if 0 < quick <= 3 else 900)      # a busy moment is tried again soon
        except KeyboardInterrupt: B.phone("", B.quiet_id(), "DELETE"); B.say("Stopped by you.")
    elif a == "setup": setup()
    elif a == "keys": keys()
    elif a == "quiet": B.phone("", B.quiet_id(), "DELETE")
    elif a == "check": checklist()
    elif a == "run": once()
    elif a == "test":
        ex, name, _, version = account(); cost_ = "a dollar" if version == "long15" else "20 cents"
        if ex.real and input(f"This sends small REAL orders and transfers, and costs less than {cost_}. Type TEST to go on: ").strip() != "TEST": return False
        p = B.lock()
        try:
            if ((B.read(name) or {}).get("want") or OUT) != OUT: raise Halt("the bot already holds something. The test is for before it starts")
            cost = order_test(ex, version); B.say(f"The {'account' if ex.real else 'pretend account'} works. Every order and transfer was read back. The test cost about ${max(cost, 0):.2f}."); return True
        finally: B.unlock(p)
    elif a == "status":
        ex, name, _, version = account(); st = B.read(name, {}); A = ex.look(); b, k = ex.spot(); B.say(f"{NAMES[version]}. {'REAL' if ex.real else 'Pretend'} account ${usd(A, (b + k) / 2):,.2f}: {A['btc'] + A['fbtc']:.6f} BTC, ${A['usdt'] + A['fusdt']:,.2f} in cash, extra ${A['ci'] * FACE:,.0f}, short {A['cs']:g} contracts. {('Stopped: ' + st['halted']) if st.get('halted') else ''}")
    elif a == "resume":
        ex, name, _, _ = account(); st = B.read(name, {}); A = ex.look()
        if st:                                             # it starts from what the account really holds now. A borrowed part that is gone waits for the next one
            w = st["want"] or OUT; x, y = w["extra"] and A["ci"] > 0, w["short"] and A["cs"] > 0
            st.update(want=dict(w, extra=x, short=y), skip_extra=bool(st.get("skip_extra") or w["extra"] and not x), skip_short=bool(st.get("skip_short") or w["short"] and not y), keep=A["btc"] + A["fbtc"] if w["half"] else None, halted=None, told=None, last=None, pending=True, seen=snap(A))
            if x: st["more"] = A["ci"]
            if y: st["bet"] = dict(st.get("bet") or {}, n=A["cs"], usd=0)
            for k in ("odd", "closing", "seen_close", "decided", "doubt"): st.pop(k, None)
            B.write(name, st)
        if os.path.exists(B.path("STOP")): os.remove(B.path("STOP"))
        B.say("Ready again.")
    elif a == "close":
        ex, name, _, _ = account()
        if ex.real and input("This sells ALL the Bitcoin in this account and closes every trade. Type CLOSE to go on: ").strip() != "CLOSE": return
        p = B.lock()
        st = B.read(name, {}) or dict(version=settings()["version"], day=None, last=None); st.update(want=dict(OUT), closing=True); B.write(name, st); open(B.path("STOP"), "w").close()      # written down first, so nothing can buy it back
        try: finish_close(ex, st, lambda: B.write(name, st)); B.say("All in cash. It stays out until you type resume.")
        except (Stop, Halt, Refused) as e: B.say(f"NOT CLOSED YET: {e}. The bot goes on trying by itself, and tells you when it is done. You can also sell by hand in MEXC's app.")
        finally: B.unlock(p)
    else: print(__doc__)

if __name__ == "__main__":
    try: main(sys.argv[1] if len(sys.argv) > 1 else "help")
    except (Stop, Halt, Refused) as e: B.say(str(e)); sys.exit(1)
    except (KeyboardInterrupt, EOFError): sys.exit(1)

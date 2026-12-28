"""The live test: paper accounts that follow the plans by themselves, order by order, at real quoted prices.

No real money and no exchange account. Each account starts with $10,000 and holds what the plan holds after its latest daily close.
The plan decides at one close and acts at the next, so an order goes out in the first hourly run after that close.
Everything is priced on one exchange, OKX, as a real account would be. Binance and Bitget only confirm the price: both were
hacked in autumn 2026. The short and the half extra use OKX Bitcoin perpetual futures and pay or receive the real funding.
A run that cannot trust its data places no order and says why. Every order and every day is written once and never changed.
The main plan has its own account ("main"), which joined on 28 December 2026: ordinary Bitcoin up to its own money, futures above
that and for every short. Its size can change daily, so it keeps one futures position that is settled at each order.
"""
import csv, json, os
import pandas as pd
from engine import plan, swing
from engine.collect import ROOT, get

START, YEAR, VERSION = 10000.0, 365.25, 2
MIN_ORDER = 10.0                       # dollars; smaller leftovers are ignored
MAX_GAP = .005                         # a price more than 0.5% from the middle one is thrown out as wrong
# Highest standard fee for a new account paying for an instant order, checked 27 December 2026. Token discounts are not counted.
TRADE_ON = "OKX"      # from the second hour of the test; the first buys were on Bitget at the same fee
SPOT = dict(Binance=.0010, OKX=.0010, Bitget=.0010); FUTURES = ("OKX futures", .0005)
NAMES = dict(main="The main plan", calm="The main plan, never above 100%", bounce="The main plan with the bounce buy", tuned="The tuned plan", tuned15="The tuned plan, 1.5 times bigger", spot="Cycle plan, buys and sells only", plan="The full cycle plan", extra="The cycle plan with the half extra", safe="The cycle plan with the early exit", hold="Just holding")
TRADES = ["time", "account", "order", "btc", "price", "dollars", "fee", "plan_date", "plan_price", "source"]

# ---------- prices ----------
def _binance(): r = get("https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol=BTCUSDT").json(); return float(r["bidPrice"]), float(r["askPrice"])
def _okx(i="BTC-USDT"): r = get(f"https://www.okx.com/api/v5/market/ticker?instId={i}").json()["data"][0]; return float(r["bidPx"]), float(r["askPx"])
def _bitget(): r = get("https://api.bitget.com/api/v2/spot/market/tickers?symbol=BTCUSDT").json()["data"][0]; return float(r["bidPr"]), float(r["askPr"])
def _swap(): return _okx("BTC-USDT-SWAP")

def quotes():
    """Best bid and ask on each exchange right now."""
    out = {}
    for n, f in (("Binance", _binance), ("OKX", _okx), ("Bitget", _bitget), (FUTURES[0], _swap)):
        try:
            b, a = f()
            if 0 < b <= a < b * 1.01: out[n] = (b, a)
            else: print(f"quote from {n} looks wrong: {b} / {a}")
        except Exception as e: print(f"quote from {n} failed: {str(e)[:60]}")
    return out

def market(q):
    """The price to trade at. None unless two exchanges agree and the one we trade on is one of them."""
    spot = {n: v for n, v in q.items() if n in SPOT}
    if len(spot) < 2: return None
    mid = float(pd.Series([sum(v) / 2 for v in spot.values()]).median()); near = lambda v: abs(sum(v) / 2 / mid - 1) <= MAX_GAP; good = {n: v for n, v in spot.items() if near(v)}
    if len(good) < 2 or TRADE_ON not in good: return None
    buy = sell = TRADE_ON; f = q.get(FUTURES[0]); f = f if f and abs(sum(f) / 2 / mid - 1) <= .02 else None
    return dict(ask=good[buy][1], buy_fee=SPOT[buy], buy_on=buy, bid=good[sell][0], sell_fee=SPOT[sell], sell_on=sell, mid=mid, futures=dict(bid=f[0], ask=f[1], fee=FUTURES[1], on=FUTURES[0]) if f else None)

def funding(after, now):
    """Funding the market really charged between two moments, as a share of the position. Positive means buyers pay sellers."""
    j = get("https://www.okx.com/api/v5/public/funding-rate-history?instId=BTC-USDT-SWAP&limit=100").json()["data"]; a, b = pd.Timestamp(after), now
    x = {pd.Timestamp(int(r["fundingTime"]), unit="ms").round("min"): float(r["realizedRate"] or r["fundingRate"]) for r in j}
    if not x or min(x) > a + pd.Timedelta(hours=9): raise RuntimeError("the funding history does not reach back far enough")
    due = {t: v for t, v in x.items() if a < t <= b}; return sum(due.values()), str(max(due)) if due else after

# ---------- what the plan holds ----------
def target(pl):
    own = bool(pl["position"]["owns"])
    return dict(own=own, half=bool(own and pl["trim"]["now"]), short=bool(not own and pl["short"]["now"]), extra=bool(own and pl["extra"]["on"]))

def waiting(pl):
    """Orders the plan has already decided and will place after the next daily close."""
    out = []
    if pl["stage"] == "buy_signal": out.append("Buy Bitcoin with all the cash")
    if pl["stage"] == "sell_signal": out.append("Sell everything")
    if pl["short"]["signal"] == "open": out.append("Open the short with a quarter of the cash")
    if pl["short"]["signal"] == "stop": out.append("Close the short")
    if pl["trim"]["signal"] == "sell": out.append("Sell half")
    elif pl["trim"]["signal"]: out.append("Buy back the half that was sold")
    if pl["extra"]["next"] == "on": out.append("Add the half extra")
    if pl["extra"]["next"] == "off": out.append("Remove the half extra")
    return out

# ---------- one account ----------
def new_account(): return dict(cash=START, btc=0.0, half=False, loan=None, short=None, fees=0.0)
def _cost(x, rate, now):
    """Cost of keeping a borrowed position: the real funding when it is tracked, otherwise the yearly rate that past results use."""
    return x["funding"] if "funding" in x else x["dollars"] * rate * max(0.0, (now - pd.Timestamp(x["since"])).total_seconds()) / 86400 / YEAR

MAIN = dict(main=2.0, calm=1.0, bounce=2.0, tuned=2.0, tuned15=2.0)       # the accounts that follow the main plan, and the largest size each may use

def new_main(): return dict(cash=START, btc=0.0, size=0.0, fut=None, loan=None, short=None, fees=0.0)

def value(a, q, now):
    """What the account would be worth if everything were closed at the middle price, before closing fees."""
    m = q["mid"]; f = (q["futures"]["bid"] + q["futures"]["ask"]) / 2 if q["futures"] else m; v = a["cash"] + a["btc"] * m
    if a["loan"]: v += a["loan"]["btc"] * f - a["loan"]["dollars"] - _cost(a["loan"], plan.EXTRA_YEARLY_COST, now)
    if a.get("fut"): v += a["fut"]["btc"] * (f - a["fut"]["price"]) - a["fut"]["funding"]
    if a["short"]: v += a["short"]["dollars"] - a["short"]["btc"] * f - _cost(a["short"], plan.SHORT_YEARLY_COST, now)
    return v

def follow(a, want, q, now, real_funding=False):
    """Brings one account to what the plan holds. Returns the orders it placed. Doing it twice places nothing the second time."""
    out = []; stamp = now.strftime("%Y-%m-%d %H:%M:%S"); fut = q["futures"]; ask, bid, bf, sf = q["ask"], q["bid"], q["buy_fee"], q["sell_fee"]; track = lambda x: {**x, "funding": 0.0, "funded_to": stamp} if real_funding else x
    def order(name, btc, price, fee, on):
        d = btc * price; f = d * fee; a["fees"] += f; out.append(dict(order=name, btc=btc, price=price, dollars=d, fee=f, source=on)); return d, f
    buy = lambda name, n: order(name, n, ask, bf, q["buy_on"]); sell = lambda name, n: order(name, n, bid, sf, q["sell_on"])
    if a["short"] and not want["short"]:
        s = a["short"]; d, f = order("Close the short", s["btc"], fut["ask"], fut["fee"], fut["on"]); a["cash"] += s["dollars"] - d - f - _cost(s, plan.SHORT_YEARLY_COST, now); a["short"] = None
    if a["loan"] and not want["extra"]:
        l = a["loan"]; d, f = order("Remove the half extra", l["btc"], fut["bid"], fut["fee"], fut["on"]); a["cash"] += d - f - l["dollars"] - _cost(l, plan.EXTRA_YEARLY_COST, now); a["loan"] = None
        if want["own"] and not want["half"] and a["cash"] < 0: n = min(a["btc"], -a["cash"] / (bid * (1 - sf))); d, f = sell("Sell a little to cover the extra's loss", n); a["btc"] -= n; a["cash"] += d - f
    if a["btc"] and not want["own"]:
        d, f = sell("Sell everything", a["btc"]); a["cash"] += d - f; a["btc"] = 0.0; a["half"] = False
    elif want["own"] and want["half"] and not a["half"]:
        if a["btc"]: d, f = sell("Sell half", a["btc"] * plan.TRIM_SHARE); a["btc"] *= 1 - plan.TRIM_SHARE; a["cash"] += d - f
        elif a["cash"] > MIN_ORDER: n = a["cash"] * (1 - plan.TRIM_SHARE) / (ask * (1 + bf)); d, f = buy("Buy", n); a["btc"] = n; a["cash"] -= d + f
        a["half"] = True
    elif want["own"] and not want["half"]:
        if a["cash"] > MIN_ORDER: n = a["cash"] / (ask * (1 + bf)); d, f = buy("Buy back the half" if a["half"] else "Buy" if not a["btc"] else "Buy with the extra's profit", n); a["btc"] += n; a["cash"] = max(0.0, a["cash"] - d - f)
        a["half"] = False
    if want["short"] and not a["short"] and a["cash"] > MIN_ORDER:
        n = a["cash"] * plan.SHORT_SHARE / fut["bid"]; d, f = order("Open the short", n, fut["bid"], fut["fee"], fut["on"]); a["short"] = track(dict(btc=n, price=fut["bid"], dollars=d, since=stamp)); a["cash"] -= f
    if want["extra"] and not a["loan"]:
        n = value(a, q, now) * plan.EXTRA_SHARE / fut["ask"]; d, f = order("Add the half extra", n, fut["ask"], fut["fee"], fut["on"]); a["loan"] = track(dict(btc=n, price=fut["ask"], dollars=d + f, since=stamp))
    return out

def follow_main(a, size, q, now):
    """Brings the main plan's account to a size: -2 to 2 times what it is worth. Same size again places nothing."""
    if size == a["size"]: return []
    out = []; stamp = now.strftime("%Y-%m-%d %H:%M:%S"); f = q["futures"]; v = value(a, q, now); s, k = swing.split(size); x = a["fut"]; have = x["btc"] if x else 0.0
    def order(name, n, price, fee, on): d = n * price; c = d * fee; a["fees"] += c; out.append(dict(order=name, btc=n, price=price, dollars=d, fee=c, source=on)); return d, c
    want = k * v / (sum((f["bid"], f["ask"])) / 2) if k else 0.0; more = want - have
    if more:
        px = f["ask"] if more > 0 else f["bid"]
        name = "Close the short" if have < 0 and want >= 0 else "Close the futures long" if have > 0 and want <= 0 else "Open a short" if want < 0 and not have else "Buy with futures" if want > 0 and not have else "Make the short larger" if want < have < 0 else "Make the short smaller" if want < 0 else "Add to the futures long" if want > have else "Cut the futures long"
        d, c = order(name, abs(more), px, f["fee"], f["on"])
        if x: a["cash"] += have * (px - x["price"]) - x["funding"]                  # profit, loss and funding so far move into cash
        a["cash"] -= c; a["fut"] = dict(btc=want, price=px, funding=0.0, funded_to=stamp, since=x["since"] if x and have * want > 0 else stamp) if want else None
    n = s * v / q["mid"] - a["btc"]
    if s == 0: n = -a["btc"]
    if n < 0 and abs(n) * q["bid"] > (0 if s == 0 else MIN_ORDER): d, c = order("Sell everything" if s == 0 else "Sell some", -n, q["bid"], q["sell_fee"], q["sell_on"]); a["btc"] = 0.0 if s == 0 else a["btc"] + n; a["cash"] += d - c
    elif n > 0:
        n = min(n, max(0.0, a["cash"]) / (q["ask"] * (1 + q["buy_fee"])))            # ordinary Bitcoin is never bought with borrowed money
        if n * q["ask"] > MIN_ORDER: d, c = order("Buy more" if a["btc"] else "Buy", n, q["ask"], q["buy_fee"], q["buy_on"]); a["btc"] += n; a["cash"] -= d + c
    a["size"] = size; return out

def charge(a, price, now, rates):
    """Adds the funding that has fallen due. A short receives what a buyer pays. If it cannot be read now, the next run catches up."""
    for k, sign in (("loan", 1), ("short", -1), ("fut", 1)):       # a futures position in the main account carries its own sign
        x = a.get(k)
        if x and "funding" in x: r, upto = rates(x["funded_to"], now); x["funding"] += sign * r * x["btc"] * price; x["funded_to"] = upto

PATIENCE = 6                           # hours after the close
def estimate(a, price, now):
    """Charges every futures position the yearly cost used in the tests since it was last charged. Always a cost, never a gain."""
    for k in ("loan", "short", "fut"):
        x = a.get(k)
        if x and "funding" in x: x["funding"] += abs(x["btc"]) * price * swing.LONG_COST / YEAR * max(0.0, (now - pd.Timestamp(x["funded_to"])).total_seconds()) / 86400; x["funded_to"] = now.strftime("%Y-%m-%d %H:%M:%S")

# ---------- one run ----------
def problems(pl, q, now):
    """Reasons not to trade. An empty list means the data can be trusted."""
    out = []; as_of = pd.Timestamp(pl["as_of"]); late = (now.normalize() - as_of).days
    if late > 1: out.append(f"the last daily close is {late} days old")
    if late < 1: out.append("the daily close is dated in the future")
    if (as_of - pd.Timestamp(pl["compass"]["as_of"])).days > 1: out.append("the indicators are more than a day behind the price")
    if not q: out.append(f"the {TRADE_ON} price could not be confirmed by a second exchange")
    elif abs(q["mid"] / pl["price"] - 1) > .35: out.append("the price is over 35% away from the last close")
    return out

def wanted(w, safety=None):
    """What each cycle plan account should hold. The early exit is left alone on a day when its rule could not be worked out."""
    W = dict(spot=dict(w, extra=False, short=False), plan=dict(w, extra=False), extra=w, hold=dict(own=True, half=False, short=False, extra=False))
    if safety: W["safe"] = dict(own=safety["own"], half=safety["half"], short=safety["short"], extra=False)
    return W

def main_step(st, pl, q, bad, now):
    """The main plan's accounts keep their own calendar: they act once for each daily close, as soon as that day's decision is final."""
    own = dict(bounce=("bounce", "size"), tuned=("tuned", "size"), tuned15=("tuned", "size15"))
    size = lambda k: (m.get(own[k][0]) or {}).get(own[k][1], m["size"]) if k in own else m["size"]
    capped = lambda k: max(-MAIN[k], min(MAIN[k], size(k)))
    m = pl.get("main"); A = {k: st["accounts"][k] for k in MAIN}; why = None; out = []; done = st.get("main_done")
    if done and pl["as_of"] <= done: return out, None
    if not m or m["as_of"] != pl["as_of"]: why = "the main plan could not be worked out"
    elif not m["ready"]: why = m["note"] or "the main plan is waiting for the day's indicators"
    elif bad: why = "; ".join(bad)
    elif not q["futures"] and any(capped(k) != a["size"] and (swing.split(capped(k))[1] or a["fut"]) for k, a in A.items()): why = "the futures price could not be read and the main plan needs it"
    else:
        out = [dict(time=now.strftime("%Y-%m-%d %H:%M UTC"), account=k, **o, plan_date=pl["as_of"], plan_price=pl["price"]) for k, a in A.items() for o in follow_main(a, capped(k), q, now)]
        st["main_missed"] = st.get("main_missed", 0) + ((pd.Timestamp(pl["as_of"]) - pd.Timestamp(done)).days - 1 if done else 0); st["main_done"] = pl["as_of"]
    return out, why

def step(st, pl, raw, now, rates=funding):
    """Takes the state, returns the new state, new orders and a new daily row if there is one. The old state is left untouched."""
    st = json.loads(json.dumps(st)) if st else dict(version=VERSION, started=now.strftime("%Y-%m-%d %H:%M UTC"), start_plan_date=pl["as_of"], accounts={k: new_account() for k in NAMES if k not in MAIN}, done=None, runs=0, held_back=0, days=0, missed_days=0, streak=0)
    st["runs"] += 1; q = market(raw); bad = problems(pl, q, now); orders = []; row = None; late = []; w = target(pl); W = wanted(w, pl.get("safety")); new = st["done"] is None or pl["as_of"] > st["done"]; A = st["accounts"]
    if "safe" not in A: A["safe"] = json.loads(json.dumps(A["plan"]))          # added on 28 December 2026 as a copy: until its rule can act, both hold the same
    for k in MAIN:
        if k not in A: A[k] = new_main(); st.setdefault("main_started", now.strftime("%Y-%m-%d %H:%M UTC"))
    if new and not bad and not q["futures"] and any(bool(A[k][x]) != W[k][y] for k in W for x, y in (("loan", "extra"), ("short", "short"))): bad.append("the futures price could not be read and an order needs it")
    if q and any(a["loan"] or a["short"] or a.get("fut") for a in A.values()):
        try:
            for a in A.values(): charge(a, q["mid"], now, rates)
        except Exception as e:
            print(f"funding could not be read: {str(e)[:80]}"); due = pl["as_of"] > (st["done"] or "") or pl["as_of"] > st.get("main_done", "")
            if due and not bad and now.hour >= PATIENCE:      # an order must never wait for ever on this: after six hours the cost is estimated instead
                for a in A.values(): estimate(a, q["mid"], now)
                st["funding_estimated"] = st.get("funding_estimated", 0) + 1; print("funding estimated from the yearly cost used in the tests")
            elif new and not bad: bad.append("the funding cost could not be read")
            elif not bad and pl["as_of"] > st.get("main_done", ""): late = ["the funding cost could not be read"]
    if new and not bad:
        for k in W:
            a = A[k]
            for o in follow(a, W[k], q, now, True): orders.append(dict(time=now.strftime("%Y-%m-%d %H:%M UTC"), account=k, **o, plan_date=pl["as_of"], plan_price=pl["price"]))
        gap = (pd.Timestamp(pl["as_of"]) - pd.Timestamp(st["done"])).days - 1 if st["done"] else 0
        st["missed_days"] += gap; st["streak"] = 1 if gap else st["streak"] + 1; st["done"] = pl["as_of"]; st["days"] += 1; row = True
    elif bad: st["held_back"] += 1
    mine, main_why = main_step(st, pl, q, bad + late, now); orders += mine
    if q: st["values"] = {k: round(value(a, q, now), 2) for k, a in A.items()}; st["price"] = round(q["mid"], 2); st["priced"] = now.strftime("%Y-%m-%d %H:%M UTC"); st.pop("cheapest", None)
    if row: row = dict(date=pl["as_of"], price=st["price"], **st["values"], owns=int(w["own"]), half=int(w["half"]), short=int(w["short"]), extra_on=int(w["extra"]), main_size=A["main"]["size"], written=now.strftime("%Y-%m-%d %H:%M UTC"))
    st.update(updated=now.strftime("%Y-%m-%d %H:%M UTC"), problems=bad, main_waiting=main_why, holds=w, next=waiting(pl), safety=pl.get("safety"))
    return st, orders, row

def _csv(p, rows, fields):
    with open(p + ".tmp", "w", newline="", encoding="utf-8") as f: w = csv.DictWriter(f, fields); w.writeheader(); w.writerows(rows)
    os.replace(p + ".tmp", p)

def run(pl, now, q=None):
    """paper.json is the only record that counts and is replaced in one move, so a crash can never lose or repeat an order. The two tables are copies of it."""
    p = f"{ROOT}/data/paper.json"; st = None
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f: st = json.load(f)
        if st.get("version") != VERSION: os.replace(p, f"{ROOT}/data/paper_first_start.json"); st = None      # started at 1:35 pm on 27 December 2026 with Kraken's fees; kept, and begun again the same day
    trades, days = (st.pop("trades", []), st.pop("log", [])) if st else ([], [])
    st, orders, row = step(st, pl, quotes() if q is None else q, now)
    trades += [{**o, "btc": round(o["btc"], 8), "price": round(o["price"], 2), "dollars": round(o["dollars"], 2), "fee": round(o["fee"], 2)} for o in orders]; days += [row] if row else []
    st.update(trades=trades, log=days)
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(st, f, indent=1)
    os.replace(p + ".tmp", p)
    if trades: _csv(f"{ROOT}/data/paper_trades.csv", trades, TRADES)
    if days: _csv(f"{ROOT}/data/paper_log.csv", days, list(days[-1]))
    print("Live test:", st.get("values", "no price"), "| orders", len(orders), "|", "; ".join(st["problems"]) or "all checks passed"); return st

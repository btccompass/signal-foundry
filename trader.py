"""The live test: paper accounts that follow the plan by themselves, order by order, at real quoted prices.

No real money and no exchange account. Each account starts with $10,000 and holds what the plan holds after its latest daily close.
The plan decides at one close and acts at the next, so an order goes out in the first hourly run after that close.
Orders pay the real ask or bid of a public exchange plus a 0.80% fee, the highest rate on Kraken Pro for a small account
(December 2026). Past results on the page use 0.15%, so this test is harsher.
A run that cannot trust its data places no order and says why. Every order and every day is written once and never changed.
"""
import csv, json, os
import pandas as pd
from engine import plan
from engine.collect import ROOT, get

FEE, START, YEAR = .008, 10000.0, 365.25
MIN_ORDER = 10.0                       # dollars; smaller leftovers are ignored
MAX_GAP = .01                          # two exchanges must agree within 1% before an order
NAMES = dict(spot="Buys and sells only", plan="The full plan", extra="The plan with the half extra", hold="Just holding")
TRADES = ["time", "account", "order", "btc", "price", "dollars", "fee", "plan_date", "plan_price", "source"]

# ---------- prices ----------
def _kraken(): r = list(get("https://api.kraken.com/0/public/Ticker?pair=XBTUSD").json()["result"].values())[0]; return float(r["b"][0]), float(r["a"][0])
def _coinbase(): r = get("https://api.exchange.coinbase.com/products/BTC-USD/ticker").json(); return float(r["bid"]), float(r["ask"])
def _binance(): r = get("https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol=BTCUSDT").json(); return float(r["bidPrice"]), float(r["askPrice"])

def quotes():
    out = []
    for n, f in (("Kraken", _kraken), ("Coinbase", _coinbase), ("Binance", _binance)):
        try:
            b, a = f()
            if 0 < b <= a < b * 1.01: out.append(dict(source=n, bid=b, ask=a))
            else: print(f"quote from {n} looks wrong: {b} / {a}")
        except Exception as e: print(f"quote from {n} failed: {str(e)[:60]}")
    return out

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
def _cost(x, rate, now): return x["dollars"] * rate * max(0.0, (now - pd.Timestamp(x["since"])).total_seconds()) / 86400 / YEAR

def value(a, q, now):
    """What the account would be worth if everything were closed at the middle price, before closing fees."""
    m = (q["bid"] + q["ask"]) / 2; v = a["cash"] + a["btc"] * m
    if a["loan"]: v += a["loan"]["btc"] * m - a["loan"]["dollars"] - _cost(a["loan"], plan.EXTRA_YEARLY_COST, now)
    if a["short"]: v += a["short"]["dollars"] - a["short"]["btc"] * m - _cost(a["short"], plan.SHORT_YEARLY_COST, now)
    return v

def follow(a, want, q, now, fee=FEE):
    """Brings one account to what the plan holds. Returns the orders it placed. Doing it twice places nothing the second time."""
    bid, ask, out = q["bid"], q["ask"], []; stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    def order(name, btc, price):
        d = btc * price; f = d * fee; a["fees"] += f; out.append(dict(order=name, btc=btc, price=price, dollars=d, fee=f)); return d, f
    if a["short"] and not want["short"]:
        s = a["short"]; d, f = order("Close the short", s["btc"], ask); a["cash"] += s["dollars"] - d - f - _cost(s, plan.SHORT_YEARLY_COST, now); a["short"] = None
    if a["loan"] and not want["extra"]:
        l = a["loan"]; d, f = order("Remove the half extra", l["btc"], bid); a["cash"] += d - f - l["dollars"] - _cost(l, plan.EXTRA_YEARLY_COST, now); a["loan"] = None
        if want["own"] and not want["half"]:                          # the extra's profit or loss is settled in Bitcoin, so the account stays fully in
            if a["cash"] < 0: n = min(a["btc"], -a["cash"] / (bid * (1 - fee))); d, f = order("Sell a little to repay the loan", n, bid); a["btc"] -= n; a["cash"] += d - f
    if a["btc"] and not want["own"]:
        d, f = order("Sell everything", a["btc"], bid); a["cash"] += d - f; a["btc"] = 0.0; a["half"] = False
    elif want["own"] and want["half"] and not a["half"]:
        if a["btc"]: d, f = order("Sell half", a["btc"] * plan.TRIM_SHARE, bid); a["btc"] *= 1 - plan.TRIM_SHARE; a["cash"] += d - f
        elif a["cash"] > MIN_ORDER: n = a["cash"] * (1 - plan.TRIM_SHARE) / (ask * (1 + fee)); d, f = order("Buy", n, ask); a["btc"] = n; a["cash"] -= d + f
        a["half"] = True
    elif want["own"] and not want["half"]:
        if a["cash"] > MIN_ORDER: n = a["cash"] / (ask * (1 + fee)); d, f = order("Buy back the half" if a["half"] else "Buy" if not a["btc"] else "Buy with the extra's profit", n, ask); a["btc"] += n; a["cash"] = max(0.0, a["cash"] - d - f)
        a["half"] = False
    if want["short"] and not a["short"] and a["cash"] > MIN_ORDER:
        n = a["cash"] * plan.SHORT_SHARE / bid; d, f = order("Open the short", n, bid); a["short"] = dict(btc=n, price=bid, dollars=d, since=stamp); a["cash"] -= f
    if want["extra"] and not a["loan"]:
        n = value(a, q, now) * plan.EXTRA_SHARE / ask; d, f = order("Add the half extra", n, ask); a["loan"] = dict(btc=n, price=ask, dollars=d + f, since=stamp)
    return out

# ---------- one run ----------
def problems(pl, q, now):
    """Reasons not to trade. An empty list means the data can be trusted."""
    out = []; as_of = pd.Timestamp(pl["as_of"]); late = (now.normalize() - as_of).days
    if late > 1: out.append(f"the last daily close is {late} days old")
    if late < 1: out.append("the daily close is dated in the future")
    if (as_of - pd.Timestamp(pl["compass"]["as_of"])).days > 1: out.append("the indicators are more than a day behind the price")
    if len(q) < 2: out.append("fewer than two exchanges answered")
    else:
        m = [(x["bid"] + x["ask"]) / 2 for x in q[:2]]
        if abs(m[0] / m[1] - 1) > MAX_GAP: out.append("two exchanges disagree on the price")
        if abs(m[0] / pl["price"] - 1) > .35: out.append("the price is over 35% away from the last close")
    return out

def step(st, pl, q, now):
    """Pure: takes the state, returns the new state, new orders and a new daily row if there is one."""
    st = json.loads(json.dumps(st)) if st else dict(started=now.strftime("%Y-%m-%d %H:%M UTC"), start_plan_date=pl["as_of"], accounts={k: new_account() for k in NAMES}, done=None, runs=0, held_back=0, days=0, missed_days=0)
    st["runs"] += 1; bad = problems(pl, q, now); orders = []; row = None; w = target(pl); new = st["done"] is None or pl["as_of"] > st["done"]
    if new and not bad:
        x = q[0]
        for k, want in (("spot", dict(w, extra=False, short=False)), ("plan", dict(w, extra=False)), ("extra", w), ("hold", dict(own=True, half=False, short=False, extra=False))):
            for o in follow(st["accounts"][k], want, x, now): orders.append(dict(time=now.strftime("%Y-%m-%d %H:%M UTC"), account=k, **o, plan_date=pl["as_of"], plan_price=pl["price"], source=x["source"]))
        gap = (pd.Timestamp(pl["as_of"]) - pd.Timestamp(st["done"])).days - 1 if st["done"] else 0
        st["missed_days"] += gap; st["streak"] = 1 if gap else st.get("streak", 0) + 1
        st["done"] = pl["as_of"]; st["days"] += 1; row = True
    elif bad: st["held_back"] += 1
    if q: st["values"] = {k: round(value(a, q[0], now), 2) for k, a in st["accounts"].items()}; st["price"] = round((q[0]["bid"] + q[0]["ask"]) / 2, 2); st["priced"] = now.strftime("%Y-%m-%d %H:%M UTC")
    if row: row = dict(date=pl["as_of"], price=st["price"], **st["values"], owns=int(w["own"]), half=int(w["half"]), short=int(w["short"]), extra_on=int(w["extra"]), written=now.strftime("%Y-%m-%d %H:%M UTC"))
    st.update(updated=now.strftime("%Y-%m-%d %H:%M UTC"), problems=bad, holds=w, next=waiting(pl))
    return st, orders, row

def _csv(p, rows, fields):
    with open(p + ".tmp", "w", newline="", encoding="utf-8") as f: w = csv.DictWriter(f, fields); w.writeheader(); w.writerows(rows)
    os.replace(p + ".tmp", p)

def run(pl, now, q=None):
    """paper.json is the only record that counts and is replaced in one move, so a crash can never lose or repeat an order. The two tables are copies of it."""
    p = f"{ROOT}/data/paper.json"; st = None
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f: st = json.load(f)
    trades, days = (st.pop("trades", []), st.pop("log", [])) if st else ([], [])
    st, orders, row = step(st, pl, quotes() if q is None else q, now)
    trades += [{**o, "btc": round(o["btc"], 8), "price": round(o["price"], 2), "dollars": round(o["dollars"], 2), "fee": round(o["fee"], 2)} for o in orders]; days += [row] if row else []
    st.update(trades=trades, log=days)
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(st, f, indent=1)
    os.replace(p + ".tmp", p)
    if trades: _csv(f"{ROOT}/data/paper_trades.csv", trades, TRADES)
    if days: _csv(f"{ROOT}/data/paper_log.csv", days, list(days[-1]))
    print("Live test:", st.get("values", "no price"), "| orders", len(orders), "|", "; ".join(st["problems"]) or "all checks passed"); return st

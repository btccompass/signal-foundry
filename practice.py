"""The practice run of the MEXC bot: the same code a real account would use, with pretend money, in every hourly update.

Two accounts, $1,000 and $100. Prices, funding and contract sizes come from MEXC. If MEXC does not answer from here, OKX's Bitcoin
futures are used for that run and the page says so. The fee is always MEXC's. No keys, no real orders.
Once a day a drill opens and closes a long and a short with a throwaway account, because the strategy itself can wait for weeks.
"""
import csv, json, os, shutil, sys, tempfile, time
from datetime import datetime, timedelta, timezone
import trader
from engine.collect import ROOT
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "mexc"))
import hold_bot as L, mexc_bot as B

START = (1000, 100)
class OnOkx(B.Pretend):
    """The same pretend account, priced on OKX. The contract is MEXC's, as read on 28 December 2026."""
    def closes(s, now, days): raise B.Stop("past prices are only read from MEXC")
    def contract(s): return dict(size=.0001, least=1.0, step=1.0, tick=.1, api=True)
    def quote(s):
        b, a = trader._swap()
        if not 0 < b <= a < b * 1.005: raise B.Stop("the price looks wrong")
        return b, a
    def funding(s, after):
        j = trader.get("https://www.okx.com/api/v5/public/funding-rate-history?instId=BTC-USDT-SWAP&limit=100").json()["data"]; return sorted((int(r["fundingTime"]), float(r["realizedRate"] or r["fundingRate"])) for r in j if int(r["fundingTime"]) > after)

def source():
    try: m = B.Market(); m.contract(); m.quote(); m.funding(0); return "MEXC", B.Pretend
    except (B.Stop, B.Halt, B.Refused) as e: print("MEXC did not answer:", str(e)[:120]); return "OKX", OnOkx

def drill(kind):
    """A long, a smaller long, a short and out again, each checked against the account."""
    keep = B.HERE; B.HERE = tempfile.mkdtemp()
    try:
        ex = kind(1000); k = ex.contract(); st = dict(day="drill", holds=0.0, goal=0.0, pending=True)
        for size in (2.0, 1.0, -3.0, 0.0):
            b, a = ex.quote(); g = B.goal(size, ex.equity(), (a + b) / 2, k); st.update(goal=g, pending=True); B.settle(ex, st, lambda: None, k)
            if abs(ex.position() - g) > max(1, abs(g) * .011): raise B.Stop(f"wanted {g:g} contracts and got {ex.position():g}")
        cost = 1000 - ex.equity(); assert 0 < cost < 25, f"the cost was ${cost:.2f}"; return dict(ok=True, cost=round(cost, 2))
    except Exception as e: return dict(ok=False, why=str(e)[:160])
    finally: shutil.rmtree(B.HERE, ignore_errors=True); B.HERE = keep

def average(ex, now, page):
    """The emergency exit's own 50-day average, against the page's. Only when both are for the same day."""
    if page.get("as_of") != (now - timedelta(days=1)).strftime("%Y-%m-%d") or not page.get("average"): return {}
    try: c = ex.closes(now, 50); gap = (sum(c) / len(c) / page["average"] - 1) * 100; return dict(average_gap=round(gap, 3), average_ok=abs(gap) < .5 and abs(c[-1] / page["price"] - 1) < .005)
    except Exception as e: return dict(average_ok=False, average_why=str(e)[:120])

def run(now=None, page=None, kind=None):
    now = now or datetime.now(timezone.utc); base = f"{ROOT}/data/mexc"; os.makedirs(base, exist_ok=True); p = f"{base}/practice.json"; old = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f: old = json.load(f)
    if page is None:
        with open(f"{ROOT}/data/main.json", encoding="utf-8") as f: page = json.load(f)
    name, kind = kind or source(); stamp = now.strftime("%Y-%m-%d %H:%M UTC"); out = dict(updated=stamp, started=old.get("started", stamp), source=name, runs=old.get("runs", 0) + 1, okx_runs=old.get("okx_runs", 0) + (name == "OKX"), accounts={}, drill=old.get("drill"), drills=old.get("drills", 0), failed_drills=old.get("failed_drills", 0))
    keep = B.HERE, B.say; said = []; B.say = lambda t: said.append(t)
    try:
        for money in START:
            B.HERE = f"{base}/{money}"; os.makedirs(B.HERE, exist_ok=True); st = B.read("pretend_state.json", {}); was = old.get("accounts", {}).get(str(money), {}); problem = None; said.clear(); ex = kind(money)
            try: B.check(ex, st, now, lambda: B.write("pretend_state.json", st), money, lambda: page); B.score(ex, st); B.write("pretend_state.json", st)
            except (B.Stop, B.Refused) as e: problem = str(e)
            except B.Halt as e: problem = str(e); st["halted"] = str(e); B.write("pretend_state.json", st)
            except Exception as e: problem = f"{type(e).__name__}: {str(e)[:120]}"
            try: value = round(ex.equity(), 2)
            except Exception: value = was.get("value", float(money))
            log = was.get("log", [])
            if not problem and st.get("day") and (not log or log[-1][0] < st["day"]): log = log + [[st["day"], value, st.get("size", 0.0) if st.get("joined") else 0.0]]
            orders = []
            if os.path.exists(B.path("pretend_trades.csv")):
                with open(B.path("pretend_trades.csv"), encoding="utf-8") as f: orders = list(csv.DictReader(f))
            out["accounts"][str(money)] = dict(start=money, value=value, size=st.get("size", 0.0) if st.get("joined") else 0.0, contracts=ex.a["vol"], entry=ex.a["price"] if ex.a["vol"] else None, fees=round(ex.a["fees"], 2), funding=round(ex.a["funding"], 2), waiting=bool(st) and not st.get("joined"), track={x: B.read("pretend_score.json", {}).get(x) for x in ("since", "ratio", "trades", "warnings")}, halted=st.get("halted"), problem=problem, orders=orders[-60:], log=log); print(f"Practice ${money}:", value, "|", problem or "ok", "|", "; ".join(said))
    finally: B.HERE, B.say = keep
    d = now.strftime("%Y-%m-%d")
    if not out["drill"] or out["drill"]["day"] != d or not out["drill"]["ok"]:
        keep = B.say; B.say = lambda t: None
        try: r = drill(kind)
        finally: B.say = keep
        out["drill"] = dict(r, day=d, source=name); out["drills"] += r["ok"]; out["failed_drills"] += not r["ok"]; print("Practice drill:", out["drill"])
    out["average"] = old.get("average")
    if not out["average"] or out["average"]["day"] != d or not out["average"]["average_ok"]:
        r = average(kind(START[0]), now, page)
        if r: out["average"] = dict(day=d, source=name, **r); print("Emergency exit's average:", out["average"])
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(out, f, indent=1, allow_nan=False)
    os.replace(p + ".tmp", p); return out

# ---------- the two long-term bots ----------
def long_drill(version, kind):
    """The whole plan in a minute with a throwaway account: buy, extra half, half sold, all sold, short, buy again."""
    keep = B.HERE; B.HERE = tempfile.mkdtemp()
    try:
        ex = kind(2000); st = dict(version=version, day="drill", last=None, pending=False, ci=0, cs=0, btc=0.0, want=dict(L.OUT)); b, a = ex.spot(); start = 2000; seen = []
        for w in (dict(own=True), dict(own=True, extra=version == "long15"), dict(own=True), dict(own=True, half=True), dict(), dict(short=True), dict(own=True), dict()):
            w = {**L.OUT, **w}; was = st["want"]
            for k, n in (("half", "keep"), ("short", "bet"), ("extra", "more")):
                if w[k] and not was[k]: st[n] = None
            st.update(want=w, pending=True); L.settle(ex, st, lambda: None); A = ex.look(); v = L.usd(A, (a + b) / 2); share = (A["btc"] + A["fbtc"]) * (a + b) / 2 / v; seen.append(round(share, 3))
            if abs(share - (.5 if w["half"] else 1.0 if w["own"] else 0.0)) > .02 or bool(A["ci"]) != w["extra"] or bool(A["cs"]) != w["short"]: raise B.Stop(f"{L.words(w)} came out as {A}")
        cost = start - v; assert 0 < cost < 40, f"the cost was ${cost:.2f}"; return dict(ok=True, cost=round(cost, 2))
    except Exception as e: return dict(ok=False, why=f"{type(e).__name__}: {str(e)[:160]}")
    finally: shutil.rmtree(B.HERE, ignore_errors=True); B.HERE = keep

def run_long(now=None, page=None, kind=None, money=1000):
    now = now or datetime.now(timezone.utc); base = f"{ROOT}/data/mexc"; p = f"{base}/long.json"; old = {}; stamp = now.strftime("%Y-%m-%d %H:%M UTC"); d = now.strftime("%Y-%m-%d"); kind = kind or L.Pretend
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f: old = json.load(f)
    if page is None:
        with open(f"{ROOT}/data/plan.json", encoding="utf-8") as f: page = json.load(f)
    out = dict(updated=stamp, started=old.get("started", stamp), runs=old.get("runs", 0) + 1, bots={}); keep = B.HERE, B.say; said = []; B.say = lambda t: said.append(t)
    try:
        for v in L.NAMES:
            B.HERE = f"{base}/{v}"; os.makedirs(B.HERE, exist_ok=True); st = B.read("pretend_state.json", {}); was = old.get("bots", {}).get(v, {}); problem = None; said.clear(); ex = kind(money); save = lambda: B.write("pretend_state.json", st)
            try: L.check(ex, st, now, save, v, money, lambda: page)
            except (B.Stop, B.Refused) as e: problem = str(e)
            except B.Halt as e:
                problem = str(e)
                if st: st["halted"] = str(e); save()
            except Exception as e: problem = f"{type(e).__name__}: {str(e)[:120]}"
            try: b, a = ex.spot(); A = ex.look(); value = round(L.usd(A, (a + b) / 2), 2)
            except Exception: A = {}; value = was.get("value", float(money))
            log = was.get("log", []); orders = []
            if not problem and st.get("day") and (not log or log[-1][0] < st["day"]): log = log + [[st["day"], value]]
            if os.path.exists(B.path("pretend_trades.csv")):
                with open(B.path("pretend_trades.csv"), encoding="utf-8") as f: orders = list(csv.DictReader(f))
            drill_ = was.get("drill")
            if not drill_ or drill_["day"] != d or not drill_["ok"]: drill_ = dict(long_drill(v, kind), day=d)
            out["bots"][v] = dict(start=money, value=value, want=st.get("want"), extra=A.get("ci", 0), short=A.get("cs", 0), halted=st.get("halted"), problem=problem, orders=orders[-60:], log=log, drill=drill_); print(f"Practice {v}:", value, "|", problem or "ok", "|", "; ".join(said), "| drill", drill_)
    finally: B.HERE, B.say = keep
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(out, f, indent=1, allow_nan=False)
    os.replace(p + ".tmp", p); return out

if __name__ == "__main__":
    try: run()
    finally: run_long()

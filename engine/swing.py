"""The main plan: follow the trend, but only when money conditions agree.

  LONG   price closes above its 50-day average and at least 1 of 4 money checks helps Bitcoin.
  SHORT  price closes below its 50-day average and none of the 4 helps.
  CASH   in every other case.
  The four-year cycle plan (plan.py) can block a trade: no short while 10+ indicators say Bitcoin is cheap, no long while the
  cycle plan has sold half after a very hot market, and none after its main sell, once its own short is open.
  SIZE   40% divided by how much Bitcoin has swung over 30 days (a year's worth), between a quarter and twice the money,
         changed only when it is more than 15% off.

Trend, direction and size are decided at each daily close (00:00 UTC) and carried out in the next hourly run.
The money checks are decided once a week, at the Sunday close, only from figures that were already published. Each week's answer
is written once to data/history/money_weeks.csv and never changed, because some figures are revised later. A figure that cannot
be read never opens a trade: a long needs a check that is known to help, and a short needs all four known not to.
"""
import csv, json, math, os
import numpy as np, pandas as pd
from . import plan, validate as V
from .collect import ROOT

AVERAGE, RISK, VOL_DAYS, MIN_SIZE, MAX_SIZE, RESIZE = 50, .40, 30, .25, 2.0, .15
SPOT_FEE, FUTURES_FEE, SLIP = .0010, .0005, .0005           # each way; slippage is added to both
LONG_COST, SHORT_COST = .12, .05                            # yearly cost of futures: longs above 1x, and shorts
START, LIVE_START = "2012-08-01", "2026-12-28"
NAME = {1: "long", -1: "short", 0: "cash"}
CHECKS = ("dollar", "global_money", "conditions", "two_year")
# Days between the date a figure describes and the moment it is certain to be public, counted back from Sunday midnight UTC
LAG = dict(dollar=7, conditions=7, us2y=3, fed_assets=4, tga=4, rrp=2, ecb=7, boj=55, eurusd=7, usdjpy=7)
OLD = dict(dollar=21, conditions=30, us2y=14, fed_assets=18, tga=18, rrp=14, ecb=28, boj=130, eurusd=21, usdjpy=21)      # older than this on the day: not used
FIELDS = ["week", *CHECKS, "basis"] + [f"{k}_{x}" for k in CHECKS for x in ("now", "was")]
def path(x): return f"{ROOT}/data/{x}"

def remember(metrics):
    """Every money figure is copied to data/money_inputs.json as soon as it is seen, so one bad hour at the source on a Sunday cannot matter."""
    p = path("money_inputs.json"); old = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}; out = dict(metrics); keep = {}
    for k in LAG:
        s = pd.Series({pd.Timestamp(a): b for a, b in old.get(k, {}).items()}, dtype=float); new = metrics.get(k)
        if new is not None and len(new): new = new.dropna(); s = pd.concat([s[~s.index.isin(new.index)], new]).sort_index()
        if len(s): out[k] = s; q = s[s.index >= s.index[-1] - pd.Timedelta(days=330)]; keep[k] = {str(a.date()): float(b) for a, b in q.items()}
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(keep, f, indent=0)
    os.replace(p + ".tmp", p); return out

# ---------- money ----------
def known(m, k, week, back=0):
    """The figure that was public on a Sunday, `back` days earlier in its own series. None if there is none or it is too old."""
    s = m.get(k)
    if s is None: return None
    s = s.dropna(); t = week - pd.Timedelta(days=LAG[k] + back); s = s[s.index <= t]
    if not len(s) or (week - pd.Timedelta(days=back) - s.index[-1]).days > OLD[k]: return None
    return float(s.iloc[-1])

def world_money(m, week, back=0):
    """Fed, European Central Bank and Bank of Japan balance sheets in $bn, less Treasury cash and reverse repos."""
    x = {k: known(m, k, week, back) for k in ("fed_assets", "tga", "rrp", "ecb", "boj", "eurusd", "usdjpy")}
    if any(v is None for v in x.values()): return None
    return x["fed_assets"] - x["tga"] - x["rrp"] + x["ecb"] * x["eurusd"] + x["boj"] / x["usdjpy"]

def read_week(m, week):
    """The four checks for one Sunday: (now, compared with, helps). helps is None when a figure is missing."""
    d = [known(m, "dollar", week, 7 * i) for i in range(20)]; avg = None if None in d else sum(d) / 20
    pairs = dict(dollar=(d[0], avg, -1), global_money=(world_money(m, week), world_money(m, week, 91), 1),
        conditions=(known(m, "conditions", week), known(m, "conditions", week, 91), -1), two_year=(known(m, "us2y", week), known(m, "us2y", week, 91), -1))
    return {k: (a, b, None if a is None or b is None else bool((a - b) * s > 1e-9)) for k, (a, b, s) in pairs.items()}

def sunday(t): t = pd.Timestamp(t).normalize(); return t - pd.Timedelta(days=(t.dayofweek + 1) % 7)

def weeks(p=None): return pd.read_csv(p or path("history/money_weeks.csv"), parse_dates=["week"]).set_index("week")

def update_weeks(metrics, last_close, now, p=None):
    """Adds the week that has just closed. A missing figure is tried again every hour for 12 hours, and nothing is traded meanwhile. Then it is written as unknown."""
    p = p or path("history/money_weeks.csv"); d = weeks(p); w = sunday(last_close); note = None
    for week in pd.date_range(d.index[-1] + pd.Timedelta(days=7), w, freq="7D"):
        r = read_week(metrics, week); missing = [k for k in CHECKS if r[k][2] is None]
        if missing and (now - week).total_seconds() < 36 * 3600: note = f"waiting for this week's figures: {', '.join(missing)}"; break
        with open(p, "a", newline="", encoding="utf-8") as f: csv.writer(f).writerow([week.date()] + ["" if r[k][2] is None else int(r[k][2]) for k in CHECKS] + ["live"] + ["" if x is None else round(x, 4) for k in CHECKS for x in r[k][:2]])
        if missing: note = f"written without: {', '.join(missing)}"
    return note

def daily(d, index):
    """Per day: how many checks are known to help, and how many are known."""
    q = d[list(CHECKS)].reindex(index, method="ffill"); return q.sum(axis=1), q.notna().sum(axis=1)

# ---------- the rule ----------
def decide(above, helps, known_, letter):
    """One day's answer: 1 long, -1 short, 0 cash, with the reason it is not trading."""
    if above:
        if helps < 1: return 0, "money"
        return (0, "cycle") if letter in ("T", "D") else (1, None)
    if known_ < 4 or helps > 0: return 0, "money"
    return (0, "cycle") if letter == "B" else (-1, None)

def needs_votes(above, helps, known_):
    """True when the cycle plan's colour could change the answer. Otherwise the day is cash whatever the 17 indicators say, and nothing has to wait for them."""
    return len({decide(above, helps, known_, L)[0] for L in "BKTD"}) > 1

def signal(c, full, letters, w):
    avg = full.rolling(AVERAGE).mean().reindex(c.index); vol = full.pct_change().rolling(VOL_DAYS).std().reindex(c.index) * np.sqrt(365)
    helps, kn = daily(w, c.index); out = []; why = []; size = []; k = 0.0
    for i in range(len(c)):
        ok = np.isfinite(avg.iloc[i]) and np.isfinite(vol.iloc[i]); s, r = decide(c.iloc[i] > avg.iloc[i], helps.iloc[i], kn.iloc[i], letters[i]) if ok else (0, "start")
        want = s * float(np.clip(RISK / vol.iloc[i], MIN_SIZE, MAX_SIZE)) if ok and s else 0.0
        if np.sign(want) != np.sign(k) or abs(want - k) > RESIZE * abs(k): k = want
        out.append(s); why.append(r); size.append(k)
    return pd.DataFrame(dict(close=c, side=out, why=why, size=size, average=avg, vol=vol, helps=helps, known=kn), c.index)

# ---------- the bounce buy: a test on paper, not part of the main plan ----------
DEEP, FAST, BOUNCE_STOP, BOUNCE_DAYS, BOUNCE_MIN = .15, 10, .10, 90, .05
def bounce(d, full):
    """When a short ends more than 15% under the 50-day average, buy once a day closes above its 10-day average, up to 1x.
    Sell at the 50-day average, 10% under the entry, after 90 days, or when the main plan trades. Returns the sizes and the trades."""
    c, a, v, s = d.close.values, d.average.values, d.vol.values, d["size"].values; f = full.rolling(FAST).mean().reindex(d.index).values
    out = s.astype(float).copy(); armed = on = False; T = []; stop = k = 0.0; at = 0
    for i in range(1, len(c)):
        if not (np.isfinite(a[i]) and np.isfinite(v[i])): continue
        gap = c[i] / a[i] - 1
        if on and (c[i] >= a[i] or c[i] < stop or i - at >= BOUNCE_DAYS or s[i] != 0):
            on = False; armed = armed and c[i] < stop; T.append((at, i, "average" if c[i] >= a[i] else "stop" if c[i] < stop else "plan" if s[i] else "time"))
        if s[i - 1] < 0 and s[i] == 0 and gap < -DEEP: armed = True
        if c[i] >= a[i] or s[i] < 0: armed = False
        if armed and not on and s[i] == 0 and gap < -BOUNCE_MIN and c[i] > f[i]: on = True; at = i; stop = c[i] * (1 - BOUNCE_STOP); k = float(np.clip(RISK / v[i], MIN_SIZE, 1.0))
        if on: out[i] = k
    if on: T.append((at, None, None))
    return pd.Series(out, d.index), T, armed, (stop if on else None)

def tuned(d, full, times=1.0):
    """The tuned plan, on test: the main plan's own trades, with three changes. A long is only ever cut, never added to; the bounce buy is
    included; and `times` makes every main plan trade bigger (shorts by 1.5 at most), up to 2x. Chosen on 28 December 2026 from 256 versions."""
    b = bounce(d, full)[0].values; s = d["size"].values; v = d.vol.values; out = np.zeros(len(d)); k = 0.0; own = 0
    for i in range(len(d)):
        side = int(np.sign(s[i]))
        if side == 0: k = float(b[i]); own = 0
        else:
            want = side * min(float(np.clip(RISK / v[i], MIN_SIZE, MAX_SIZE)) * (times if side > 0 else min(times, 1.5)), MAX_SIZE)
            if own != side or (want < k * (1 - RESIZE) if side > 0 else abs(want - k) > RESIZE * abs(k)): k = want
            own = side
        out[i] = k
    return pd.Series(out, d.index)

# ---------- bigger sizes: an option shown on the Today page, not part of the main plan ----------
# times: how much bigger, most: the limit. The rest was tested once with every day's highest and lowest price, 1 January 2013 to 27 December 2026:
# worst fall % since 2019 and since 2013, and the move % that was still left before liquidation on the closest day, with that day.
SIZES = [dict(times=1, most=2.0, fall_2019=25, fall_2013=41, left=45, day="2013-01-04"), dict(times=1.5, most=2.0, fall_2019=30, fall_2013=45, left=42, day="2025-10-10"),
         dict(times=2, most=4.0, fall_2019=37, fall_2013=54, left=23, day="2018-11-12"), dict(times=3, most=4.0, fall_2019=51, fall_2013=69, left=19, day="2025-10-10")]
SIZES_TESTED = "2026-12-30"
def bigger(d, times, most, both=False):
    """The main plan's own entries and exits, with every trade `times` bigger, up to `most`. A long is only ever cut, never added to: at 3 times
    bigger the main plan's own resizing would have been liquidated in 2013, and this did not.
    While a long makes money, its real leverage shrinks by itself, and can already be under the new, smaller size. Then "cutting" to that size would
    mean buying. Since 30 December 2026 nothing is done on such a day: the size only changes when coins are really sold.
    With `both` it also gives what the trade really is that day, as a multiple of the money. Someone who comes late opens at that, never at the older, bigger size."""
    s, v, c = d["size"].values, d.vol.values, d.close.values; out = np.zeros(len(d)); now = np.zeros(len(d)); k = held = real = 0.0
    for i in range(len(d)):
        if real: m = c[i] / c[i - 1] - 1; real = real * (1 + m) / (1 + real * m - abs(real) * (LONG_COST if real > 0 else SHORT_COST) / 365.25)          # what the trade really is today, as a multiple of the money
        side = int(np.sign(s[i])); was = int(np.sign(k)); want = side * min(float(np.clip(RISK / v[i], MIN_SIZE, MAX_SIZE)) * times, most) if side else 0.0
        if side != was: k = held = real = want
        elif side > 0 and want < k * (1 - RESIZE):
            k = want
            if want < real: held = real = want
        elif side < 0 and abs(want - k) > RESIZE * abs(k): k = held = real = want
        out[i] = held; now[i] = real
    return (pd.Series(out, d.index), pd.Series(now, d.index)) if both else pd.Series(out, d.index)

def sizes_page(d):
    """`d` starts at START, like the account the page shows for the main plan."""
    out = []; per = float(np.clip(RISK / d.vol.iloc[-1], MIN_SIZE, MAX_SIZE))
    for q in SIZES:
        own = q["times"] == 1; s, real = (d["size"], None) if own else bigger(d, q["times"], q["most"], True); e = account(d.close, s); y = e.groupby(e.index.year).last(); st = stats(e, pd.Timestamp("2018-12-31"))
        o = dict(q, growth=st["per_year_pct"], fall_2019=max(q["fall_2019"], st["worst_fall_pct"]), now=round(abs(float(s.iloc[-1])), 3), next=round(min(per * q["times"], q["most"]), 2), gone=bool(e.iloc[-1] <= 0))
        if not own: o.update(real=round(min(abs(float(real.iloc[-1])), abs(float(s.iloc[-1]))), 3), size=[int(round(abs(v) * 100)) for v in s], years={str(a): round((float(y[a] / y[a - 1]) - 1) * 100) for a in y.index if a >= 2013}, trades=[[t["pot_pct"], t["size"], t["last_size"]] for t in trades(d.assign(size=s), e)])
        out.append(o)
    return dict(tested=SIZES_TESTED, rows=out)

def tuned_page(d, full):
    p = d.close.loc[START:]; q = {"main": d["size"], "tuned": tuned(d, full), "tuned15": tuned(d, full, 1.5)}; e = {k: account(p, s.loc[START:]) for k, s in q.items()}; yr = {k: v.groupby(v.index.year).last() for k, v in e.items()}
    return dict(size=round(float(q["tuned"].iloc[-1]), 3), size15=round(float(q["tuned15"].iloc[-1]), 3), results=[dict(year=y, **{k: stats(v, pd.Timestamp(y - 1, 12, 31)) for k, v in e.items()}) for y in (2013, 2019, 2023)],
        years=[dict(year=int(y), **{k: round((float(v[y] / v[y - 1]) - 1) * 100) for k, v in yr.items()}) for y in yr["main"].index if y >= 2019])

def bounce_page(d, full):
    b, T, armed, stop = bounce(d, full); x = d.iloc[-1]; n = len(d) - 1; f = float(full.loc[:d.index[-1]].iloc[-FAST:].mean()); e = account(d.close.loc[START:], b.loc[START:]); m = account(d.close.loc[START:], d["size"].loc[START:]); on = bool(T and T[-1][1] is None)
    row = lambda i, j, w: dict(start=str(d.index[i].date()), end=None if j is None else str(d.index[j].date()), price=round(float(d.close.iloc[i]), 2), end_price=round(float(d.close.iloc[n if j is None else j]), 2), move_pct=round((float(d.close.iloc[n if j is None else j]) / float(d.close.iloc[i]) - 1) * 100, 1), size=round(float(b.iloc[i]), 2), why_exit=w)
    return dict(size=round(float(b.iloc[-1]), 3), on=on, armed=bool(armed), stop=None if stop is None else round(float(stop), 2), target=round(float(x.average), 2), fast=round(f, 2), trades=[row(*q) for q in T if str(d.index[q[0]].date()) >= START],
        results=[dict(year=y, bounce=stats(e, pd.Timestamp(y - 1, 12, 31)), main=stats(m, pd.Timestamp(y - 1, 12, 31))) for y in (2013, 2019)])

# ---------- one account, the same steps the live test takes ----------
def split(size):
    """Up to 1x long is ordinary Bitcoin. The rest of a long, and every short, is futures."""
    return min(max(size, 0.0), 1.0), size - min(max(size, 0.0), 1.0)

def account(price, size, late=0, fee=1.0, long_cost=LONG_COST, short_cost=SHORT_COST):
    """Value of 1 unit at each close. Coins are bought or sold only when the size changes, and are left alone in between."""
    p, s = np.asarray(price, float), np.asarray(size, float); s = np.r_[np.zeros(late), s[:len(s) - late]] if late else s
    cash, spot, fut, entry, k = 1.0, 0.0, 0.0, 0.0, 0.0; v = np.ones(len(p)); sf, ff = fee * (SPOT_FEE + SLIP), fee * (FUTURES_FEE + SLIP)
    for i in range(len(p)):
        if i and fut: cash += fut * (p[i] - p[i - 1]) - abs(fut) * p[i - 1] * (long_cost if fut > 0 else short_cost) / 365.25
        v[i] = max(cash + spot * p[i], 0.0)
        if s[i] != k and v[i] > 0:
            a, b = split(s[i]); ns, nf = a * v[i] / p[i], b * v[i] / p[i]
            cost = abs(ns - spot) * p[i] * sf + abs(nf - fut) * p[i] * ff
            if a >= 1.0: ns -= cost / p[i]                              # all in: the fee comes out of the coins
            cash = v[i] - cost - ns * p[i]; spot, fut, k = ns, nf, s[i]; v[i] -= cost
    return pd.Series(v, price.index)

# ---------- everything the page needs ----------
# Growth a year % and worst fall % over two smaller cycles (low to top, then the fall after it). The market of 2018-26 redrawn, 28 December 2026.
WEAK = [("5 times, then a 60% fall", (70, 28), (50, 67), (19, 73)), ("3.2 times, then a 50% fall", (51, 36), (36, 70), (13, 76)), ("2.5 times, then a 45% fall", (46, 35), (29, 71), (9, 77)), ("2 times, then a 40% fall", (42, 34), (22, 73), (5, 78))]

def stats(e, a):
    e = e.loc[a:]; y = (e.index[-1] - e.index[0]).days / 365.25
    return dict(per_year_pct=round(((e.iloc[-1] / e.iloc[0]) ** (1 / y) - 1) * 100), worst_fall_pct=round(-(e / e.cummax() - 1).min() * 100), today=round(float(e.iloc[-1] / e.iloc[0] * 10000)))

def left(side, x):
    """Why a trade ended, read from the day it ended."""
    above = bool(x.close > x.average)
    if above != (side > 0): return "average"
    return "money" if (x.helps < 1 if side > 0 else x.helps > 0 or x.known < 4) else "cycle"

def trades(d, e):
    """Every long and short: when, at what price, how far Bitcoin moved its way, and what it did to the whole pot after costs."""
    out = []; g = (d.side != d.side.shift()).cumsum(); n = len(d) - 1; pos = {t: i for i, t in enumerate(d.index)}
    for _, x in d.groupby(g):
        s = int(x.side.iloc[0])
        if not s: continue
        a, b = pos[x.index[0]], pos[x.index[-1]] + 1; live = b > n; b = min(b, n); p, q = float(d.close.iloc[a]), float(d.close.iloc[b]); before = float(e.iloc[a - 1]) * 1.0 if a else 1.0
        out.append(dict(side=s, start=str(d.index[a].date()), end=None if live else str(d.index[b].date()), price=round(p, 2), end_price=round(q, 2), move_pct=round(s * (q / p - 1) * 100, 1), pot_pct=round((float(e.iloc[b]) / before - 1) * 100, 1), size=round(abs(float(x["size"].iloc[0])), 2), last_size=round(abs(float(x["size"].iloc[-1])), 2), most=round(float(x["size"].abs().max()), 2), why_exit=None if live else left(s, d.iloc[b])))
    return out

def build(metrics, pl, now, cycle=None):
    """`pl` is the cycle plan's own page data; its colours decide the blocks. `cycle` is that plan's value at each close, for comparison."""
    full = V.load().close; start = pl["chart"]["start"]; c = full.loc[start:pl["as_of"]]; m = remember(metrics); note = update_weeks(m, c.index[-1], now); w = weeks()
    whole = signal(c, full, pl["chart"]["plan"], w); d = whole.loc[START:]; e = account(d.close, d["size"]); t = d.index[-1]; x = d.iloc[-1]; prev = d.iloc[-2]; side, size = int(x.side), float(x["size"])
    wk = w.index[w.index <= t][-1]; row = w.loc[wk]; num = lambda k: None if pd.isna(row.get(k)) else float(row[k])
    checks = [dict(key=k, helps=None if pd.isna(row[k]) else bool(row[k]), now=num(k + "_now"), was=num(k + "_was")) for k in CHECKS]
    soon = wk + pd.Timedelta(days=7); r = read_week(m, soon); ahead = dict(date=str(soon.date()), helps=sum(v[2] is True for v in r.values()), known=sum(v[2] is not None for v in r.values()), checks={k: v[2] for k, v in r.items()})
    helps, kn = int(x.helps), int(x.known); T = trades(d, e); letter = pl["chart"]["plan"][-1]; votes_ok = pl["compass"]["as_of"] >= pl["as_of"] or now.hour >= 12 or not needs_votes(bool(x.close > x.average), helps, kn)
    base = pd.concat([e.rename("main")] + ([cycle.reindex(d.index).rename("cycle")] if cycle is not None else []) + [d.close.rename("hold")], axis=1)
    cmp_ = []
    for y in (2013, 2019, 2023):
        a = pd.Timestamp(y - 1, 12, 31); q = base.loc[a:]; keep = [i for i in range(len(q)) if i % 7 == 0 or i == len(q) - 1]
        cmp_.append(dict(year=y, **{k: stats(base[k], a) for k in base}, dates=[str(q.index[i].date()) for i in keep], lines={k: [round(float(q[k].iloc[i] / q[k].iloc[0] * 10000)) for i in keep] for k in base}))
    yr = {k: base[k].groupby(base.index.year).last() for k in base}; years = [dict(year=int(y), **{k: round((float(v[y] / v[y - 1]) - 1) * 100) for k, v in yr.items()}) for y in yr["main"].index if y >= 2013]
    done = [q for q in T if q["end"]]; w5 = [q["pot_pct"] for q in done if q["start"] >= "2019"]
    since = d.index[(d.side != d.side.shift()).values][-1]; per = float(1.0 / x.vol * RISK)
    return dict(updated=now.strftime("%Y-%m-%d %H:%M UTC"), as_of=str(t.date()), price=float(x.close), side=side, size=round(size, 3), why=x.why if side == 0 else None, letter=letter, ready=bool(votes_ok and not (note or "").startswith("waiting")), note=note, since=str(since.date()),
        average=round(float(x.average), 2), average_days=AVERAGE, above=bool(x.close > x.average), gap_pct=round((float(x.close) / float(x.average) - 1) * 100, 1), flat=[round(float(np.r_[full.loc[:t].iloc[-(AVERAGE - n):].values, [float(x.close)] * n].mean())) for n in (14, 28)],
        swing_pct=round(float(x.vol) * 100), size_if_trading=round(float(np.clip(per, MIN_SIZE, MAX_SIZE)), 2), risk_pct=round(RISK * 100), max_size=MAX_SIZE,
        money=dict(week=str(wk.date()), helps=helps, known=kn, checks=checks, next=ahead, since=str(d.index[(d.helps != d.helps.shift()).values][-1].date())),
        cycle_blocks=dict(shorts=letter == "B", longs=letter in ("T", "D")), changed=bool(int(prev.side) != side or abs(float(prev["size"]) - size) > 1e-9),
        trades=T, results=cmp_, years=years, record=dict(count=len(w5), won=sum(q > 0 for q in w5), average_win=round(float(np.mean([q for q in w5 if q > 0]))), average_loss=round(float(np.mean([q for q in w5 if q <= 0])), 1), worst=min(w5), worst_year=round(float((e / e.shift(365) - 1).loc["2020":].min() * 100)), a_year=round(len(w5) / ((t - pd.Timestamp("2019-01-01")).days / 365.25)), without_best_two=without_best(e, [q for q in done if q["start"] >= "2019"], 2)),
        sizes=sizes_page(d), bounce=bounce_page(whole, full), tuned=tuned_page(whole, full), leverage=[dict(key=k, **{f"y{y}": stats(account(d.close, s), pd.Timestamp(y - 1, 12, 31)) for y in (2019, 2023)}) for k, s in (("full", d["size"]), ("cap", d["size"].clip(-1, 1)), ("long", d["size"].clip(0, 1)))],
        weak=[dict(name=n, main=a, cycle=b, hold=h) for n, a, b, h in WEAK], live_start=LIVE_START,
        chart=dict(start=str(d.index[0].date()), side="".join("LSC"[0 if s > 0 else 1 if s < 0 else 2] for s in d.side), money="".join(str(int(v)) for v in d.helps), size=[int(round(abs(v) * 100)) for v in d["size"]]))

def without_best(e, done, n):
    """Growth a year since 2019 if the best n trades had not happened."""
    a = e.loc["2018-12-31":]; y = (a.index[-1] - a.index[0]).days / 365.25; g = math.log(a.iloc[-1] / a.iloc[0]) - sum(sorted((math.log(1 + q["pot_pct"] / 100) for q in done), reverse=True)[:n]); return round((math.exp(g / y) - 1) * 100)

def log(o):
    """One line a day, never rewritten."""
    p = path("main_log.csv"); new = not os.path.exists(p)
    if not new:
        with open(p, encoding="utf-8") as f:
            if o["as_of"] in {r["date"] for r in csv.DictReader(f)}: return False
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new: w.writerow(["date", "price", "side", "size", "average_50d", "money_checks_helping", "money_checks_known", "why_not", "written"])
        w.writerow([o["as_of"], o["price"], NAME[o["side"]], o["size"], o["average"], o["money"]["helps"], o["money"]["known"], o["why"] or "", o["updated"]])
    return True

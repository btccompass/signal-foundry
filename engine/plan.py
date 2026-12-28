"""The macro plan: Compass finds the bottom area, the four-year calendar finds the top area.

Rules, decided at each daily close and carried out at the next close:
  BUY   BTC Compass has 10+ buy votes (never during the selling season).
  HOLD  through weak patches and hot signals. A weak patch is shown as a warning, not a sell.
  SELL  in the last quarter of the top year (2013, 2017, 2021, 2025, 2029), when the weekly trend is
        broken, or on 31 December at the latest.
  SHORT after the sell, once: when a close falls under the 100-day average, with a quarter of the cash.
        It ends when the plan buys again, or if a close is 20% above the entry.
  TRIM  while holding: after the market runs very hot, a close under the 50-day average sells half. It is bought
        back when daily RSI is under 35 with price 10% lower, on a new high, or after 240 days.
        Its record is mixed (5 of 7), so its trades are listed on the page.
  EXTRA a test on paper, not part of the plan: half as much Bitcoin again, with borrowed money, while the plan holds
        everything and the daily close is above its 50-day average.

Two earlier versions are still simulated and logged so the live record can show which held up.
"""
import csv, io, os, re
import numpy as np, pandas as pd
from . import validate as V
from .collect import ROOT, get

COMPASS = "https://raw.githubusercontent.com/btccompass/btccompass.github.io/main/signal_history.csv"
BUY_VOTES, SELL_VOTES = 10, 5
KEEP_DAYS = 14          # a failed indicator keeps its last vote this long
RECORD_START = "2026-12-24"
SHORT_AVERAGE, SHORT_SHARE, SHORT_STOP, SHORT_YEARLY_COST = 100, .25, .20, .05
HOT = dict(over_200d=1.8, weekly_rsi=75, rise_90d_pct=50); HOT_DAYS = 45
EXTRA_SHARE, EXTRA_AVERAGE, EXTRA_YEARLY_COST, EXTRA_START = .5, 50, .12, "2026-12-26"
TRIM_SHARE, TRIM_AVERAGE, TRIM_RSI, TRIM_DROP, TRIM_MAX_DAYS = .5, 50, 35, .10, 240

def update_compass():
    """BTC Compass writes each row just after midnight UTC, so a row describes the day before its date."""
    p = f"{ROOT}/data/history/compass.csv"; d = pd.read_csv(p, dtype={"date": str}).set_index("date")
    live = pd.read_csv(io.StringIO(get(COMPASS).text), dtype={"date_utc": str}).drop_duplicates("date_utc", keep="last")
    live = live.sort_values("date_utc"); seen = {}
    for _, r in live.iterrows():
        day = str((pd.Timestamp(r["date_utc"]) - pd.Timedelta(days=1)).date()); votes = with_kept(r, seen)
        if day not in d.index: d.loc[day] = [*votes, "live"]
    d.sort_index().to_csv(p); return "ok"

def with_kept(r, seen):
    """The day's buy and sell votes. An indicator that could not be read keeps its last vote for up to KEEP_DAYS days. Without this, a few
    failed sources could end the green colour, which is what stops shorts while Bitcoin is cheap. `seen` holds each one's last figure."""
    t = pd.Timestamp(r["date_utc"]); old = {}
    for _, items in GROUPS:
        for k, *_ in items:
            if k not in r.index: continue
            if pd.notna(r[k]): seen[k] = (t, r[k])
            elif k in seen and (t - seen[k][0]).days <= KEEP_DAYS: old[k] = seen[k][1]
    kept = [i["vote"] for g in indicators(old) for i in g["items"]] if old else []
    return int(r["value"]) + kept.count("cheap"), int(r["risk"]) + kept.count("risky")

def season(t):
    """Four-year calendar. 'midterm' is the US election cycle; lows have clustered Nov to Jan, tops Oct to Dec."""
    y, m = t.year, t.month; k = y % 4
    if (k == 2 and m >= 11) or (k == 3 and m == 1): n = "bottoming"
    elif k == 1 and m >= 10: n = "topping"
    elif k == 2: n = "falling"
    else: n = "climbing"
    return n

def time_out(index):
    """The time version stays out from November after a US presidential election until the following October."""
    y, m = index.year % 4, index.month
    return pd.Series(((y == 1) & (m >= 11)) | ((y == 2) & (m < 10)), index)

def load():
    d = V.load(); s = pd.read_csv(f"{ROOT}/data/history/compass.csv", parse_dates=["date"]).set_index("date")
    c = d.close.loc[s.index[0]:]; votes = s[["value", "risk"]].reindex(c.index).ffill()
    wk = d.close.resample("W").last(); band = pd.concat([wk.rolling(20).mean(), wk.ewm(span=21, adjust=False).mean()], axis=1)
    hi = band.max(axis=1).reindex(d.index, method="ffill"); lo = band.min(axis=1).reindex(d.index, method="ffill")
    up = V.latch(d.close > hi, d.close < lo).reindex(c.index)
    return c, votes, up, hi.reindex(c.index), lo.reindex(c.index), s

def selling_season(t): return t.year % 4 == 1 and t.month >= 10

def simulate(c, votes, up):
    P, val, risk, T, ix = c.values, votes.value.values, votes.risk.values, up.values, c.index
    pend = None; own = hot = False; trades = []; owned = np.zeros(len(P)); patches = []; patch = None; high = 0.0
    for i, t in enumerate(ix):
        if pend == "sell" and own:
            own = False; trades.append(dict(i=i, side="sell"))
            if patch: patch["end"] = i; patches.append(patch); patch = None
        elif pend == "buy" and not own: own, hot = True, False; trades.append(dict(i=i, side="buy"))
        pend = None; season_ = selling_season(t)
        if patch and (P[i] > patch["high"] or val[i] >= BUY_VOTES): patch["end"] = i; patches.append(patch); patch = None
        if own:
            if val[i] >= BUY_VOTES: hot = False
            elif risk[i] >= SELL_VOTES: hot = True
            if season_ and (T[i] == 0 or (t.month, t.day) == (12, 31)): pend = "sell"
            elif hot and not season_ and not patch and i and T[i] == 0 and T[i - 1] == 1: patch = dict(start=i, high=high)
        elif val[i] >= BUY_VOTES and not season_: pend = "buy"
        high = max(high, P[i]); owned[i] = own
    return pd.Series(owned, ix), trades, pend, hot, patches, patch

def simulate_short(c, own, avg):
    """One short per cycle, after the plan's sell. Decided at a daily close, done at the next one."""
    P, O, A = c.values, own.values, avg.reindex(c.index).values; out = []; cur = None; pend = None; armed = False
    for i in range(len(P)):
        if i and O[i - 1] and not O[i]: armed = True
        if O[i]:
            if cur: cur.update(end=i, end_price=P[i], why="plan bought"); out.append(cur)
            cur = pend = None; armed = False; continue
        if pend == "open": cur = dict(i=i, price=P[i]); armed = False
        elif pend == "stop": cur.update(end=i, end_price=P[i], why="stop"); out.append(cur); cur = None
        pend = None
        if cur and P[i] >= cur["price"] * (1 + SHORT_STOP): pend = "stop"
        elif armed and P[i] < A[i]: pend = "open"
    return out, cur, pend, armed

def short_factor(c, shorts):
    """Daily growth from the shorts: a quarter of the cash, a fee each way and a yearly cost to stay short."""
    f = np.ones(len(c)); P = c.values
    for q in shorts:
        a, b = q["i"], q.get("end", len(P) - 1); e = 1 + SHORT_SHARE * (1 - P[a:b + 1] / q["price"] - V.COST - SHORT_YEARLY_COST * np.arange(b - a + 1) / 365.25)
        if "end" in q: e[-1] -= SHORT_SHARE * V.COST
        f[a] *= e[0]; f[a + 1:b + 1] *= e[1:] / e[:-1]
    return pd.Series(f, c.index)

def heat(full):
    """How stretched the market is, from daily closes. The weekly RSI uses finished weeks plus the week in progress."""
    wk = full.resample("W").last(); g = wk.diff(); up = g.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean().values; dn = (-g.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean().values
    k = np.maximum(wk.index.searchsorted(full.index) - 1, 0); d = full.values - wk.values[k]; u = (up[k] * 13 + np.maximum(d, 0)) / 14; v = (dn[k] * 13 + np.maximum(-d, 0)) / 14
    h = pd.DataFrame(dict(over_200d=full / full.rolling(200).mean(), weekly_rsi=100 - 100 / (1 + u / np.maximum(v, 1e-12)), rise_90d_pct=full.pct_change(90) * 100), full.index)
    h["hot"] = (h.over_200d >= HOT["over_200d"]) & (h.weekly_rsi >= HOT["weekly_rsi"]) & (h.rise_90d_pct >= HOT["rise_90d_pct"]); return h

def rsi(x, n=14):
    g = x.diff(); up = g.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(); dn = (-g.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, 1e-12))

def simulate_trim(c, own, full, hot):
    """Sell half after a very hot spell, buy it back lower. Only while the plan holds, never started in the selling season."""
    k = c.index; P, O, H = c.values, own.values, hot.reindex(k).values; E = full.ewm(span=TRIM_AVERAGE, adjust=False).mean().reindex(k).values
    R, top = rsi(full).reindex(k).values, full.rolling(91, min_periods=1).max().reindex(k).values; out = []; cur = pend = None; last = None
    for i in range(len(P)):
        if not O[i]:
            if cur and "i" in cur: cur.update(end=i, end_price=P[i], why="plan sold"); out.append(cur)
            cur = pend = last = None; continue
        if pend == "sell": cur.update(i=i, price=P[i])
        elif pend: cur.update(end=i, end_price=P[i], why=pend); out.append(cur); cur = None
        pend = None
        if cur:
            if R[i] < TRIM_RSI and P[i] <= (1 - TRIM_DROP) * cur["price"]: pend = "oversold"
            elif P[i] > cur["high"]: pend = "new high"
            elif i - cur["i"] >= TRIM_MAX_DAYS: pend = "time limit"
        else:
            if H[i]: last = i
            if last is not None and i - last <= HOT_DAYS and P[i] < E[i] and not selling_season(k[i]): pend, cur, last = "sell", dict(high=top[i]), None
    return out, cur if cur and "i" in cur else None, pend, None if last is None or len(P) - 1 - last > HOT_DAYS else len(P) - 1 - last, float(E[-1])

def trim_factor(c, trims):
    """Daily growth compared with keeping everything: half the coins become cash until they are bought back."""
    f = np.ones(len(c)); P = c.values
    for q in trims:
        a, b = q["i"], q.get("end", len(P) - 1); e = (1 - TRIM_SHARE) + TRIM_SHARE * (1 - V.COST) * q["price"] / P[a:b + 1]
        if "end" in q and q["why"] != "plan sold": e[-1] -= TRIM_SHARE * V.COST * q["price"] / P[b]
        f[a] *= e[0]; f[a + 1:b + 1] *= e[1:] / e[:-1]
    return pd.Series(f, c.index)

def simulate_extra(c, own, off, avg):
    """The test: decided at a daily close, carried out at the next one, and gone the moment the plan sells or half sells."""
    free = (own.values > 0) & ~np.asarray(off, bool); want = (c > avg.reindex(c.index)).values & free
    held = np.zeros(len(c), bool); held[1:] = want[:-1] & free[1:]
    return held, bool(want[-1])

def extra_growth(c, base, held):
    """The plan's own curve plus the extra. Each time, half the pot is borrowed once, kept untouched, and repaid on the way out."""
    P, B, v, start = c.values, base.values, np.ones(len(c)), None
    for i in range(len(c)):
        if start is None: v[i] = v[i - 1] * B[i] / B[i - 1] if i else 1.0
        else:
            g = P[i] / P[start]; out = not held[i]
            v[i] = pot * (B[i] / B[start] + EXTRA_SHARE * (g - 1 - EXTRA_YEARLY_COST * (i - start) / 365.25 - V.COST - (V.COST * g if out else 0)))
            if out: start = None
        if held[i] and start is None: start, pot = i, v[i]; v[i] = pot * (1 - EXTRA_SHARE * V.COST)
    return pd.Series(v, c.index)

def extra_compare(c, curves):
    """The plan with and without the extra, and plain holding, each from $10,000 at the start of the year."""
    out = []
    for y in (2018, 2023):
        a = pd.Timestamp(y - 1, 12, 31); rows = {}
        for n, q in curves.items():
            e = q.loc[a:]; r = stats(q, a); rows[n] = dict(today=round(float(e.iloc[-1] / e.iloc[0] * 10000)), per_year_pct=r["per_year_pct"], worst_fall_pct=r["worst_fall_pct"])
        keep = [i for i in range(len(e)) if i % 7 == 0 or i == len(e) - 1]
        out.append(dict(year=y, start=str(a.date()), **rows, dates=[str(e.index[i].date()) for i in keep], lines={n: [round(float(q.loc[a:].iloc[i] / q.loc[a] * 10000)) for i in keep] for n, q in curves.items()}))
    return out

def extra_years(curves):
    g = {n: q.groupby(q.index.year).last() for n, q in curves.items()}
    return [dict(year=int(y), **{n: round((float(q[y] / q[y - 1]) - 1) * 100) for n, q in g.items()}) for y in g["plan"].index if y >= 2018]

def extra_trades(c, a, z, on):
    """What each extra did to the borrowed money itself, after fees and the cost of borrowing."""
    out = []
    for i, j in zip(a, z):
        j = min(j, len(c) - 1); live = on and i == a[-1]; p, q = float(c.iloc[i]), float(c.iloc[j])
        out.append(dict(start=str(c.index[i].date()), end=None if live else str(c.index[j].date()), price=round(p, 2), end_price=round(q, 2), pct=round((q / p - 1 - EXTRA_YEARLY_COST * (j - i) / 365.25 - V.COST * (1 if live else 2)) * 100, 1)))
    return out

def extra_block(c, base, held, want, avg, holding, half, first):
    dt = lambda i: str(c.index[i].date()); e = extra_growth(c, base, held); d = np.diff(np.r_[0, held.astype(int), 0]); a, z = np.where(d == 1)[0], np.where(d == -1)[0]
    s = pd.Timestamp(EXTRA_START); g = lambda q: float(q.iloc[-1] / q.loc[s]) if s in q.index else 1.0; t = e.index[-1]; on = bool(held[-1])
    money = lambda q: round(float(q.iloc[-1] / q.loc[first] * 10000))
    return dict(on=on, next="on" if want and not on else "off" if on and not want else None, average=round(float(avg.iloc[-1]), 2), average_days=EXTRA_AVERAGE, share_pct=round(EXTRA_SHARE * 100), yearly_cost_pct=round(EXTRA_YEARLY_COST * 100),
        blocked=None if holding and not half else "sold" if not holding else "half", since=dt(a[-1]) if on else None, start=EXTRA_START, days=max(0, int((t - s).days)),
        switched_on=int(sum(i > c.index.searchsorted(s) for i in a)), score=dict(extra=round((g(e) - 1) * 100, 2), plan=round((g(base) - 1) * 100, 2)),
        trades=extra_trades(c, a, z, on), years=extra_years(dict(extra=e, plan=base, hold=c)), compare=extra_compare(c, dict(extra=e, plan=base, hold=c)), past=dict(since_2015=stats(e, "2015-01-01"), today=money(e)))

def simulate_compass(c, votes):
    """BTC Compass's own strategy: buy at 10+ buy votes, keep until 5+ sell votes, then stay out until the next buy."""
    buy = votes.value >= BUY_VOTES; want = V.latch(buy, (votes.risk >= SELL_VOTES) & ~buy); own = want.shift(1).fillna(0)
    step = own.diff().fillna(own.iloc[0]); trades = [dict(i=i, side="buy" if x > 0 else "sell") for i, x in enumerate(step.values) if x]
    now = "Buy" if buy.iloc[-1] else "Sell" if votes.risk.iloc[-1] >= SELL_VOTES else "Hold, stop buying" if want.iloc[-1] else "Stay out"
    return own, trades, now

def simulate_trend(c, votes, up):
    """Earlier version: sell when the trend breaks after a hot market, rebuy on a new high."""
    P, val, risk, T = c.values, votes.value.values, votes.risk.values, up.values
    pend = None; own = False; hot = False; kind = None; peak = 0.0; trades = []; owned = np.zeros(len(P)); hots = np.zeros(len(P), bool)
    for i in range(len(P)):
        if pend == "sell" and own:
            own = False; trades.append(dict(i=i, side="sell")); 
        elif pend in ("buy", "rebuy") and not own:
            own, kind, hot, peak = True, pend, False, P[i]; trades.append(dict(i=i, side=pend))
        pend = None; buy = val[i] >= BUY_VOTES
        if own:
            peak = max(peak, P[i])
            if buy: hot = False
            else:
                hot = hot or risk[i] >= SELL_VOTES
                if T[i] == 0 and (hot or kind == "rebuy"): pend = "sell"
        elif buy: pend = "buy"
        elif trades and T[i] == 1 and P[i] > peak: pend = "rebuy"
        owned[i] = own; hots[i] = own and hot
    return pd.Series(owned, c.index), trades, pend, bool(hots[-1]), peak

def curve(c, owned):
    """Value of 1 unit. `owned` is the position held after each close; a change costs one fee."""
    h = owned.shift(1).fillna(0); net = (1 + h * c.pct_change().fillna(0)) * (1 - owned.diff().abs().fillna(owned.iloc[0]) * V.COST)
    return net.cumprod()

def stats(e, a):
    e = e.loc[a:]; y = (e.index[-1] - e.index[0]).days / 365.25
    return dict(since=str(e.index[0].date()), per_year_pct=round(((e.iloc[-1] / e.iloc[0]) ** (1 / y) - 1) * 100), worst_fall_pct=round(-(e / e.cummax() - 1).min() * 100))

GROUPS = [("What holders paid", [("mvrv", "MVRV", "{:.2f}", 1, 2.5, "Price against the average holder's cost"), ("nupl", "NUPL", "{:.2f}", 0, .7, "Share of the market sitting in profit"), ("puell", "Puell Multiple", "{:.2f}", .5, 2.2, "Miner income against its yearly average")]),
 ("Price against its past", [("mayer", "Mayer Multiple", "{:.2f}", .8, 2.2, "Price against its 200-day average"), ("wma200", "200-week average", "{:+.0f}%", 0, 200, "Distance above or below the 200-week average"), ("ma2y", "2-year average", "{:.2f}x", 1, 5, "Price against its two-year average"), ("ahr999", "Ahr999", "{:.2f}", .45, 4, "Price against its long-run growth line")]),
 ("Momentum", [("rsi_d", "RSI, 14 days", "{:.0f}", 30, 75, "Speed of recent moves"), ("rsi_w", "RSI, 14 weeks", "{:.0f}", 35, 80, "The same, slower"), ("pi", "Pi Cycle", "{:.2f}", .75, 1, "Two averages that crossed near past tops")]),
 ("The wider crypto market", [("dom", "Bitcoin dominance", "{:.0f}%", -58, -42, "Bitcoin's share of all crypto"), ("alt", "Altcoin season", "{:.0f}%", 25, 75, "Share of big coins beating Bitcoin"), ("cbbi", "CBBI", "{:.0f}", 25, 85, "A blend of other cycle measures"), ("spx", "Against the S&P 500", "{:+.0f}%", -20, 50, "90-day return minus the stock market's")]),
 ("Mood and money", [("fng", "Fear & Greed", "{:.0f}", 25, 75, "Crowd mood, 0 is extreme fear"), ("m2", "US money supply", "{:+.1f}%", -5, 0, "Growth over a year"), ("dxy", "US dollar", "{:.2f}", 1, 1.03, "Against its 50-day average")])]

def limit(k, f, x, high):
    """A threshold as words: 'under 1.00', 'over 58%'."""
    up = bool(high) != (k in ("dom", "m2")); return ("over " if up else "under ") + f.format(abs(x) if k in ("dom", "m2") else x)

def daily_colours(c, votes, own, compass_own, short, half):
    """One letter a day for the chart: B buy, K hold, S selling, H in cash, D in cash with the short open, T half sold."""
    v, r, ix = votes.value.values, votes.risk.values, c.index; a, b = [], []
    for i in range(len(ix)):
        s = selling_season(ix[i])
        a.append("B" if v[i] >= BUY_VOTES and not s else "S" if own.iloc[i] and s else "T" if half[i] else "K" if own.iloc[i] else "D" if short[i] else "H")
        b.append("B" if v[i] >= BUY_VOTES else "S" if r[i] >= SELL_VOTES else "K" if compass_own.iloc[i] else "H")
    return "".join(a), "".join(b)

def cycles(e, T, shorts):
    """Each long with the short that followed it, as growth of the whole pot after fees. Longs include the half sells."""
    out = []; x = lambda a, b: round(float(e.loc[b] / e.loc[a]), 4)
    for i in range(0, len(T) - 1, 2):
        b, s = T[i]["date"], T[i + 1]["date"]; end = T[i + 2]["date"] if i + 2 < len(T) else str(e.index[-1].date()); q = next((q for q in shorts if s <= q["opened"] <= end), None)
        out.append(dict(long_x=x(b, s), short_x=x(s, end), both_x=x(b, end), short=q))
    return out

def growth(E, T, base="2018-01-01"):
    """$10,000 put in at the first buy after `base`, after fees, for the plan, Compass and holding."""
    first = next(x["date"] for x in T if x["side"] == "buy" and x["date"] >= base); v = lambda q, d: round(float(E[q].loc[d] / E[q].loc[first] * 10000)); last = E["plan"].index[-1]
    steps = []; b = None
    for x in T:
        if x["date"] < first: continue
        if x["side"] == "buy": b = x
        else: steps.append(dict(bought=b["date"], buy=b["price"], sold=x["date"], sell=x["price"], value=v("plan", x["date"])))
    for q, x in zip(steps, [x["date"] for x in T if x["side"] == "buy" and x["date"] > first]): q["after_short"] = v("plan", x)
    return dict(since=first, steps=steps, today=v("plan", last), hold=v("hold", last), compass=v("compass", last))

def shown(f, x, limits):
    """The reading as text. One that would round onto a limit gets more digits, so 0.998 never reads as 1.00."""
    t = f.format(x)
    for more in range(1, 4):
        if not any(x != abs(l) and f.format(abs(l)).lstrip("+") == t.lstrip("+-") for l in limits): break
        t = re.sub(r"\.(\d)f", lambda m: f".{int(m[1]) + more}f", f).format(x)
    return t

def indicators(row):
    """Compass's own thresholds. Negative limits mean higher is better (dominance, money supply)."""
    out = []
    for g, items in GROUPS:
        rows = []
        for k, name, f, lo, hi, what in items:
            try: x = float(row[k])
            except (KeyError, TypeError, ValueError): x = float("nan")
            if x != x: rows.append(dict(name=name, what=what, value="No data", vote="none", cheap=limit(k, f, lo, 0), risky=limit(k, f, hi, 1))); continue
            if k == "dom": vote = "cheap" if x > 58 else "risky" if x < 42 else "neutral"
            elif k == "m2": vote = "cheap" if x > 5 else "risky" if x < 0 else "neutral"
            elif k == "pi": vote = "cheap" if x < lo else "risky" if x >= hi else "neutral"
            else: vote = "cheap" if x < lo else "risky" if x > hi else "neutral"
            rows.append(dict(name=name, what=what, value=shown(f, x, (lo, hi)), vote=vote, cheap=limit(k, f, lo, 0), risky=limit(k, f, hi, 1)))
        out.append(dict(group=g, items=rows))
    return out

def next_dates(t):
    """The next (or current) bottom season, and the next (or current) selling season."""
    y = t.year
    while not (y % 4 == 1 and t <= pd.Timestamp(y, 12, 31)): y += 1
    return dict(selling_start=f"{y}-10-01", selling_end=f"{y}-12-31", cycle_start=f"{y-3}-11-01", cycle_end=f"{y+1}-10-31")

def build(now):
    c, votes, up, hi, lo, raw = load(); own, trades, pend, hot, patches, patch = simulate(c, votes, up)
    full = V.load().close; avg = full.rolling(SHORT_AVERAGE).mean(); shorts, sh, spend, armed = simulate_short(c, own, avg); ht = heat(full).reindex(c.index)
    trims, half, tpend, hot_ago, ema = simulate_trim(c, own, full, ht.hot)
    t, p = c.index[-1], float(c.iloc[-1]); val, risk = int(votes.value.iloc[-1]), int(votes.risk.iloc[-1]); trend = bool(up.iloc[-1])
    seen = raw.index[raw.index <= t][-1]; age = (t - seen).days; holding = bool(own.iloc[-1]); dt = lambda i: str(c.index[i].date()); px = lambda i: round(float(c.iloc[i]), 2)
    def table(ts):
      T = []; entry = None
      for x in ts:
        i = x["i"]; r = dict(date=dt(i), side=x["side"], price=px(i))
        if x["side"] == "sell":
            top = c.iloc[entry:min(i + 366, len(c))].max(); r.update(result_pct=round((c.iloc[i] / c.iloc[entry] - 1) * 100), of_top_pct=round(c.iloc[i] / top * 100))
        else:
            entry = i; f = c.iloc[i:i + 366]; r.update(fell_further_pct=round(-(f.min() / c.iloc[i] - 1) * 100), days_to_low=int((f.idxmin() - c.index[i]).days), complete=len(f) == 366)
        T.append(r)
      return T
    T = table(trades); oc, tc, cnow = simulate_compass(c, votes); TC = table(tc)
    def pat(q):
        e = q.get("end", len(c) - 1); f = c.iloc[q["start"]:e + 1]
        return dict(start=dt(q["start"]), end=dt(e) if "end" in q else None, price=px(q["start"]), fell_further_pct=round(-(f.min() / f.iloc[0] - 1) * 100), days=int((c.index[e] - c.index[q["start"]]).days))
    W = [pat(q) for q in patches]; now_patch = pat(patch) if patch else None; usd = lambda v: f"${v:,.0f}"; nd = next_dates(t); year = nd["selling_start"][:4]
    past = [x for x in T if x["side"] == "buy" and x["complete"]]; se = season(t); m = lambda v: usd(v)
    if pend == "buy": stage, head, sub = "buy_signal", "Compass says buy", "Bitcoin is cheap by 10 or more measures. The plan buys at the next daily close."
    elif pend == "sell": stage, head, sub = "sell_signal", "Time to sell", "It is the selling season and the rule has been met. The plan sells at the next daily close."
    elif holding and selling_season(t): stage, head, sub = "selling_season", "Selling season", f"The plan sells before the year ends: when the weekly trend breaks (a close below {m(lo.iloc[-1])}), or on 31 December."
    elif holding and val >= BUY_VOTES: stage, head, sub = "buy_zone", "Buy zone", "Compass says Bitcoin is cheap" + (", and this is the season when past cycles hit bottom." if se == "bottoming" else ".")
    elif holding and now_patch: stage, head, sub = "weak_patch", "Weak patch", "The plan keeps holding. It does not sell outside the selling season."
    elif holding: stage, head, sub = "hold", "Hold", f"The buy zone has passed. The plan holds until the last quarter of {year}."
    else: stage, head, sub = "wait", "Wait in cash", "The plan has sold and waits for Compass to say Bitcoin is cheap again."
    warn = None
    if stage in ("buy_zone", "buy_signal") and past:
        w = [x["fell_further_pct"] for x in past]; warn = f"This is where the plan is weakest. After its {len(past)} earlier buys, Bitcoin fell another {min(w)}% to {max(w)}% before recovering."
    elif now_patch:
        warn = f"This has happened {len(W)} times before" + (", and each time Bitcoin later made a new high" if all(c.iloc[q["start"]:].max() > q["high"] for q in patches) else "") + f". It first fell as much as {max(x['fell_further_pct'] for x in W)}% further. If a top ever comes early, it will look like this too."
    elif stage == "selling_season": g = [x["of_top_pct"] for x in T if x["side"] == "sell"]; warn = f"The plan has sold at anywhere from {min(g)}% to {max(g)}% of the top price. It aims for the top area, not the top day."
    stretch = ht.iloc[-1]
    if tpend == "sell": warn = "The market ran very hot and has now closed below its 50-day average. The plan sells half at the next daily close."
    elif half and tpend: warn = "Time to buy back the half that was sold, at the next daily close."
    elif half: warn = f"Half was sold at {m(half['price'])}. The plan waits to buy it back lower. Two of the first seven of these trades lost money."
    elif holding and hot_ago is not None and stage in ("hold", "weak_patch"):
        warn = "The market is very hot" + ("" if hot_ago == 0 else f" (last seen {hot_ago} days ago)") + f". If it closes below its 50-day average, {m(ema)}, the plan sells half." + (f" {warn}" if warn else "")
    if age > 2: warn = f"BTC Compass has not updated for {age} days, so its votes are old." + (f" {warn}" if warn else "")
    nxt = []
    if holding and val >= BUY_VOTES: nxt.append(dict(when=f"Compass drops below {BUY_VOTES} buy votes", then="The buy zone ends. The plan keeps holding."))
    if holding and not trend: nxt.append(dict(when=f"A close above {m(hi.iloc[-1])}", then="The weekly trend turns up, a first sign that the low is in."))
    if holding and not selling_season(t): nxt.append(dict(when=f"October to December {year}", then="The plan sells."))
    if half: nxt.append(dict(when=f"Daily RSI under {TRIM_RSI}, with price at or below {m(half['price'] * (1 - TRIM_DROP))}", then="The plan buys back the half it sold.")); nxt.append(dict(when=f"A close above {m(half['high'])}", then="The plan buys the half back anyway, at a loss."))
    elif holding and not selling_season(t): nxt.append(dict(when=f"Very hot: {HOT['over_200d']}x the 200-day average (now {stretch.over_200d:.2f}x), with weekly RSI at {HOT['weekly_rsi']} or more (now {stretch.weekly_rsi:.0f})", then="If price then closes below its 50-day average within 45 days, the plan sells half."))
    if armed and not holding and spend != "open": nxt.append(dict(when=f"A close below the {SHORT_AVERAGE}-day average, {m(avg.iloc[-1])}", then="The plan opens its short with a quarter of the cash."))
    if sh: nxt.append(dict(when=f"A close above {m(sh['price'] * (1 + SHORT_STOP))}", then="The short is stopped out."))
    if not holding: nxt.append(dict(when=f"Compass reaches {BUY_VOTES} buy votes (now {val})", then="The plan buys."))
    def short_row(q):
        e = q.get("end", len(c) - 1); f = c.iloc[q["i"]:e + 1]
        return dict(opened=dt(q["i"]), price=px(q["i"]), closed=dt(e) if "end" in q else None, close_price=px(e), why=q.get("why"), result_pct=round((1 - c.iloc[e] / q["price"]) * 100), worst_rise_pct=round((f.max() / q["price"] - 1) * 100))
    def trim_row(q):
        e = q.get("end", len(c) - 1); return dict(sold=dt(q["i"]), price=px(q["i"]), bought=dt(e) if "end" in q else None, back_price=px(e), why=q.get("why"), more_pct=round((q["price"] / c.iloc[e] - 1) * 100))
    ot, ttr, *_ = simulate_trend(c, votes, up); alt = ot.where(~time_out(c.index), 0.0)
    every = shorts + ([sh] if sh else []); core = curve(c, own); on = np.zeros(len(c), bool)
    for q in every: on[q["i"]:q.get("end", len(c) - 1) + 1] = True
    halves = trims + ([half] if half else []); off = np.zeros(len(c), bool)
    for q in halves: off[q["i"]:q.get("end", len(c) - 1) + 1] = True
    E = dict(plan=core * short_factor(c, every).cumprod() * trim_factor(c, halves).cumprod(), core=core, compass=curve(c, oc), trend_plan=curve(c, ot), trend_plan_time=curve(c, alt), hold=curve(c, own * 0 + 1)); first = c.index[trades[0]["i"]]; since = pd.Timestamp(RECORD_START)
    k = lambda q: round(float(q.iloc[-1] / q.loc[since] * 100), 2) if since in q.index else None
    avg50 = full.rolling(EXTRA_AVERAGE).mean().reindex(c.index); now_off = off.copy()
    for q in trims: now_off[q["end"]] = False                  # the day the half is bought back, the plan holds everything again
    held, want = simulate_extra(c, own, now_off, avg50); gr = growth(E, T)
    sp, sc = daily_colours(c, votes, own, oc, on, off)
    try:
        live = pd.read_csv(io.StringIO(get(COMPASS).text)).iloc[-1]; ind = indicators(live); ind_date = str(live["date_utc"])
    except Exception: ind, ind_date = None, None
    names = dict(plan="Our macro plan", core="Our plan without the half sells and the short", compass="Compass on its own", hold="Buying once and holding", trend_plan="Earlier version: sell on trend breaks, rebuy on new highs", trend_plan_time="Earlier version plus calendar exit")
    return dict(_curve=E["plan"], updated=now.strftime("%Y-%m-%d %H:%M UTC"), as_of=str(t.date()), price=p, stage=stage, headline=head, detail=sub, warning=warn, next=nxt,
        compass=dict(buy_votes=val, sell_votes=risk, as_of=str(seen.date()), buy_needed=BUY_VOTES, sell_needed=SELL_VOTES, indicators=ind, indicators_date=ind_date),
        position=dict(owns=holding, since=T[-1]["date"], price=T[-1]["price"], change_pct=round((p / T[-1]["price"] - 1) * 100, 1)),
        trend=dict(up=trend, turns_up_above=round(float(hi.iloc[-1])), breaks_below=round(float(lo.iloc[-1]))),
        time=dict(season=se, **nd), trades=T, short=dict(share_pct=round(SHORT_SHARE * 100), stop_pct=round(SHORT_STOP * 100), average_days=SHORT_AVERAGE, yearly_cost_pct=round(SHORT_YEARLY_COST * 100), now=short_row(sh) if sh else None, signal=spend, armed=bool(armed), trades=[short_row(q) for q in shorts]),
        trim=dict(share_pct=round(TRIM_SHARE * 100), rsi=TRIM_RSI, drop_pct=round(TRIM_DROP * 100), average_days=TRIM_AVERAGE, now=trim_row(half) if half else None, signal=tpend, trades=[trim_row(q) for q in trims]),
        heat=dict(now=bool(stretch.hot), days_ago=hot_ago, over_200d=round(float(stretch.over_200d), 2), weekly_rsi=round(float(stretch.weekly_rsi)), rise_90d_pct=round(float(stretch.rise_90d_pct))), compass_plan=dict(says=cnow, owns=bool(oc.iloc[-1]), since=TC[-1]["date"], price=TC[-1]["price"], trades=TC), weak_patches=W, weak_patch_now=now_patch,
        tested=[dict(id=n, name=names[n], full=stats(q, first), since_2015=stats(q, "2015-01-01")) for n, q in E.items()],
        extra=extra_block(c, E["plan"], held, want, avg50, holding, bool(half), gr["since"]), growth=gr, cycles=cycles(E["plan"], T, [short_row(q) for q in every]),
        record=dict(start=RECORD_START, days=int((t - since).days), **{n: k(q) for n, q in E.items()}),
        chart=dict(start=str(c.index[0].date()), close=[float(f"{x:.5g}") for x in c.values], plan=sp, compass=sc))

def log_extra(o):
    """One line a day for the test, never rewritten."""
    p = f"{ROOT}/data/extra_log.csv"; new = not os.path.exists(p); q = o["extra"]
    if not new:
        with open(p, encoding="utf-8") as f:
            if o["as_of"] in {r["date"] for r in csv.DictReader(f)}: return False
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new: w.writerow(["date", "price", "average_50d", "extra_on", "next", "plan_pct", "plan_with_extra_pct", "written"])
        w.writerow([o["as_of"], o["price"], q["average"], int(q["on"]), q["next"] or "", q["score"]["plan"], q["score"]["extra"], o["updated"]])
    return True

def log(o):
    """One line a day, never rewritten. This is the live record."""
    p = f"{ROOT}/data/plan_log.csv"; new = not os.path.exists(p)
    if not new:
        with open(p, encoding="utf-8") as f:
            if o["as_of"] in {r["date"] for r in csv.DictReader(f)}: return False
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new: w.writerow(["date", "price", "stage", "owns", "buy_votes", "sell_votes", "trend_up", "season", "plan_index", "compass_index", "trend_plan_index", "trend_plan_time_index", "hold_index", "written"])
        r = o["record"]; w.writerow([o["as_of"], o["price"], o["stage"], int(o["position"]["owns"]), o["compass"]["buy_votes"], o["compass"]["sell_votes"], int(o["trend"]["up"]), o["time"]["season"], r["plan"], r["compass"], r["trend_plan"], r["trend_plan_time"], r["hold"], o["updated"]])
    return True

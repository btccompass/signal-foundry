"""Turns raw series into observations, detected changes, a three-scenario thesis and a scored forecast ledger."""
import json, os
import numpy as np, pandas as pd
from .collect import METRICS, ROOT

WHY = {"mvrv": "Below 1 the average coin is held at a loss. It has usually come late in bear markets, and price has usually fallen further first.",
 "mvrv_z": "Same idea as MVRV, scaled by history. Around or below 0 is historically cheap.", "realized_price": "Average on-chain cost of all coins. A falling value means holders are locking in losses.",
 "puell": "Miner income against its yearly average. Low values mean miners are under pressure.", "fear_greed": "Crowd mood. Extremes matter, the middle does not.",
 "funding": "Cost of holding leveraged longs. Negative means shorts are paying.", "open_interest": "Size of leveraged positions on one exchange, not the whole market.", "dvol": "Price swings that options traders expect.",
 "stablecoins": "Dollars already inside crypto and able to buy.", "fed_funds": "The base price of money.", "us10y": "Benchmark borrowing cost.", "real10y": "The return on safe assets after inflation. Rising is a headwind for Bitcoin.",
 "curve": "Below zero has often come before recessions, with long and variable lags.", "dollar": "A stronger dollar tightens global financial conditions.", "hy_spread": "Stress in risky company debt. A sharp rise is a warning for all risk assets.",
 "fed_assets": "Part of the net liquidity sum.", "tga": "Cash the Treasury holds outside markets. Rising drains liquidity.", "rrp": "Cash parked at the Fed.", "net_liquidity": "Fed assets minus Treasury cash minus reverse repo. A rough gauge of dollars in markets.",
 "m2": "Money supply. Moves slowly and is reported with a long delay.", "cpi": "Drives what the Fed can do next.", "sp500": "Risk appetite in the largest market."}

def rsi(c, n=14):
    d = c.diff(); u = d.clip(lower=0).ewm(alpha=1/n, adjust=False, min_periods=n).mean(); l = (-d.clip(upper=0)).ewm(alpha=1/n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + u / l)

def price_series(c):
    wk = c.resample("W").last(); full = wk[wk.index <= c.index[-1]]      # finished weeks only, as in plan.py
    wk.index = wk.index[:-1].append(c.index[-1:])      # date an unfinished week by its latest day
    return {"btc": ("Bitcoin daily close", "$", c, "Everything else is judged against this."),
     "sma200": ("200-day average", "$", c.rolling(200).mean(), "The usual line between long uptrends and downtrends."),
     "sma365": ("365-day average", "$", c.rolling(365).mean(), "CryptoQuant's dividing line between bull and bear markets."),
     "sma200w": ("200-week average", "$", c.rolling(1400).mean(), "A long-run floor that has broken before, in 2022 and now."),
     "support_band": ("Weekly support band, upper edge", "$", pd.concat([full.rolling(20).mean(), full.ewm(span=21, adjust=False).mean()], axis=1).max(axis=1), "Cowen's band: support in bull markets, resistance in bear markets."),
     "rsi_d": ("RSI, 14-day", "", rsi(c), "Momentum. Oversold can stay oversold in a downtrend."), "rsi_w": ("RSI, 14-week", "", rsi(wk), "Slower momentum, fewer false alarms."),
     "drawdown": ("Below the all-time high close", "%", (c / c.cummax() - 1) * 100, "Past cycle lows were 77% to 93% down on daily closes."),
     "vol30": ("Realised volatility, 30-day", "%", c.pct_change().rolling(30).std() * 365 ** .5 * 100, "How violent the market is now.")}

def observe(key, label, unit, s, source, url, stale_days, why, now):
    s = s.dropna()
    if not len(s): return None
    v, as_of = float(s.iloc[-1]), s.index[-1]; prev = float(s.iloc[-2]) if len(s) > 1 else None
    win = s.loc[as_of - pd.Timedelta(days=1461):]; age = (now.normalize() - as_of).days
    return dict(metric=key, label=label, value=round(v, 4), unit=unit, previous=None if prev is None else round(prev, 4),
        direction="flat" if prev is None or v == prev else "up" if v > prev else "down",
        percentile_4y=round(float((win <= v).mean() * 100)) if len(win) >= 48 else None, as_of=str(as_of.date()), collected=now.strftime("%Y-%m-%d %H:%M UTC"),
        source=source, url=url, quality="stale" if age > stale_days else "ok", age_days=age, significance=why)

def observations(price, src, metrics, now):
    out = {}
    for k, (label, unit, s, why) in price_series(price).items():
        out[k] = observe(k, label, unit, s, f"{src} close, computed here" if k != "btc" else src, "https://www.binance.com/en/trade/BTC_USDT", 9 if k in ("support_band", "rsi_w") else 2, why, now)
    for k, s in metrics.items():
        m = METRICS.get(k, ("Net dollar liquidity", "$bn", "FRED, computed here", "https://fred.stlouisfed.org/", 14))
        out[k] = observe(k, m[0], m[1], s, m[2], m[3], m[4], WHY.get(k, ""), now)
    return {k: v for k, v in out.items() if v}

# ---------- change detection ----------
LINES = [("mvrv", 1, "MVRV crossed {d} 1: the average holder is now {x}", ("in profit", "at a loss")), ("mvrv", 3, "MVRV crossed {d} 3: {x}", ("historically stretched", "no longer stretched")),
         ("funding", 0, "Funding turned {x}", ("positive: longs are paying", "negative: shorts are paying")), ("fear_greed", 20, "Fear & Greed crossed {d} 20: {x}", ("extreme fear is easing", "extreme fear")),
         ("fear_greed", 80, "Fear & Greed crossed {d} 80: {x}", ("extreme greed", "extreme greed is easing")), ("curve", 0, "The yield curve turned {x}", ("positive", "negative"))]

def changes(obs, series, old, stance, old_stance):
    out = []; add = lambda lvl, key, text: out.append(dict(level=lvl, metric=key, text=text))
    if not old: return out
    for k, lvl, t, x in LINES:
        if k in obs and k in old and (obs[k]["value"] >= lvl) != (old[k]["value"] >= lvl):
            up = obs[k]["value"] >= lvl; add("high", k, t.format(d="above" if up else "below", x=x[0] if up else x[1]))
    for k in ("sma200", "sma365", "sma200w", "support_band", "realized_price"):
        if k in obs and k in old and "btc" in old:
            a, b = obs["btc"]["value"] >= obs[k]["value"], old["btc"]["value"] >= old[k]["value"]
            if a != b: add("high", k, f"Bitcoin closed {'above' if a else 'below'} its {obs[k]['label'].lower()} (${obs[k]['value']:,.0f})")
    for k, s in series.items():
        s = s.dropna()
        if k not in obs or k not in old or obs[k]["as_of"] == old[k]["as_of"] or len(s) < 60: continue
        if k in ("sma200", "sma365", "sma200w", "support_band", "drawdown", "vol30"): continue
        d = (s.pct_change() if (s > 0).all() and k not in ("funding", "curve") else s.diff()).replace([np.inf, -np.inf], np.nan).dropna()
        h = d.iloc[-366:-1]; z = (d.iloc[-1] - h.mean()) / h.std() if h.std() else 0
        if abs(z) >= 3: add("medium", k, f"{obs[k]['label']} moved {z:+.1f} standard deviations in one reading ({old[k]['value']:,.2f} to {obs[k]['value']:,.2f})")
    for k in obs:
        if k in old and obs[k]["quality"] == "stale" and old[k]["quality"] == "ok": add("data", k, f"{obs[k]['label']} has gone stale (last reading {obs[k]['as_of']})")
    for k in old:
        if k not in obs: add("data", k, f"{old[k]['label']} could not be collected")
    if old_stance and old_stance != stance: add("high", "thesis", f"The thesis changed from “{old_stance}” to “{stance}”")
    return out

# ---------- thesis ----------
def thesis(obs, price, series, research):
    g = lambda k: obs[k]["value"] if k in obs and obs[k]["quality"] == "ok" else None
    n_ep = len(research["mvrv_below_1_episodes"]); lvl = lambda k: obs[k]["value"]
    p = obs["btc"]["value"]; bull, bear, missing = [], [], []; usd = lambda x: f"${x:,.0f}"
    def e(side, area, text): (bull if side else bear).append(dict(area=area, text=text))
    s200, s365, band, rp, mv = lvl("sma200"), lvl("sma365"), lvl("support_band"), g("realized_price"), g("mvrv")
    if rp is None and mv: rp = p / mv
    if obs["btc"]["quality"] != "ok": missing.append("A current price")
    slope = price.rolling(200).mean().diff(30).iloc[-1]                       # these overlap heavily, so they count as one point a side
    marks = [(p > s200, f"its 200-day average ({usd(s200)})"), (p > s365, f"its 365-day average ({usd(s365)})"), (p > band, f"the weekly support band ({usd(band)})")]
    for side, word in ((True, "above"), (False, "below")):
        hit = [t for ok, t in marks if ok == side]
        if hit: e(side, "Trend", f"Price is {word} {', '.join(hit[:-1]) + ' and ' if len(hit) > 1 else ''}{hit[-1]}." + (f" The 200-day average is {'rising' if slope > 0 else 'falling'}." if (slope > 0) == side else ""))
    if mv is not None:
        if mv < 1.2: e(True, "Valuation", f"MVRV is {mv:.2f}. {f'The average holder is at a loss, which happened in only {n_ep} earlier periods since 2011' if mv < 1 else 'Price is close to the average holder’s cost'}.")
        elif mv > 3: e(False, "Valuation", f"MVRV is {mv:.2f}, a level seen near past tops.")
    else: missing.append("On-chain valuation")
    if g("puell") is not None and (g("puell") < .6 or g("puell") > 2.5): e(g("puell") < .6, "Miners", f"Puell Multiple is {g('puell'):.2f}: miner income is {'depressed' if g('puell') < .6 else 'unusually high'}.")
    if "realized_price" in series and len(series["realized_price"]) > 31:
        r = series["realized_price"]; ch = (r.iloc[-1] / r.asof(r.index[-1] - pd.Timedelta(days=30)) - 1) * 100
        if abs(ch) > 1: e(ch > 0, "Holders", f"Realised price has {'risen' if ch > 0 else 'fallen'} {abs(ch):.1f}% in 30 days: {'new money is coming in' if ch > 0 else 'holders are still selling at a loss'}.")
    w = g("rsi_w")
    if w is not None and (w < 35 or w > 75): e(w < 35, "Momentum", f"Weekly RSI is {w:.0f}, {'washed out' if w < 35 else 'overheated'}.")
    m30 = (p / price.iloc[-31] - 1) * 100; e(m30 > 0, "Momentum", f"Price is {abs(m30):.0f}% {'higher' if m30 > 0 else 'lower'} than 30 days ago.")
    macro = 0
    for k, good_up, t in (("net_liquidity", True, "Net dollar liquidity"), ("dollar", False, "The broad dollar"), ("real10y", False, "The 10-year real yield"), ("hy_spread", False, "The high-yield credit spread"), ("stablecoins", True, "Stablecoin supply")):
        if g(k) is None: continue
        then = series[k].asof(series[k].index[-1] - pd.Timedelta(days=91))      # by date: these series update at different speeds
        if pd.isna(then): continue
        macro += 1; up = series[k].iloc[-1] > then; e(up == good_up, "Macro", f"{t} is {'higher' if up else 'lower'} than three months ago.")
    if macro < 3: missing.append("Macro and liquidity")
    if g("fear_greed") is not None:
        f = g("fear_greed")
        if f < 25 or f > 75: e(f < 25, "Sentiment", f"Fear & Greed is {f:.0f}: {'extreme fear' if f < 25 else 'extreme greed'}.")
    else: missing.append("Sentiment")
    if g("funding") is not None:
        f = series["funding"].iloc[-7:].mean()
        if f < 0 or f > .03: e(f < 0, "Derivatives", f"Seven-day average funding is {f:.3f}%: {'shorts are paying' if f < 0 else 'longs are crowded'}.")
    else: missing.append("Derivatives")
    up, cheap, near, rich = p > s200, mv is not None and mv < 1, mv is not None and mv < 1.2, mv is not None and mv > 3
    top = price.idxmax(); reset = "mvrv" not in series or p >= price.max() or (series["mvrv"].loc[top:] < 1).any()      # has the average holder been at a loss since the top?
    stance = ("Uptrend, stretched valuation" if rich else "Uptrend" if reset else "Uptrend, but it began without the usual washout") if up and p > s365 else "Recovery attempt, not confirmed" if up else \
             "Downtrend, historically cheap: possible bottom, not confirmed" if cheap else "Downtrend, getting cheaper" if near else "Downtrend"
    low = price.loc[top:].min(); lowd = price.loc[top:].idxmin()
    have = 6 - len(missing); trend_side = sum(x["area"] == "Trend" for x in bull); clash = bull and bear and .33 < len(bull) / (len(bull) + len(bear)) < .67
    conf = "Low" if have <= 3 or obs["btc"]["quality"] != "ok" else "Medium" if clash or missing or have < 6 else "High"
    ep = research["mvrv_below_1_episodes"]; falls = sorted(abs(x["further_fall_pct"]) for x in ep)
    bear_now = not up
    S = {"bull": dict(title="The low is in", summary=f"{usd(low)} on {lowd:%d %b %Y} was the closing low, and a new uptrend is forming." if bear_now else "The uptrend continues.",
            support=bull, against=bear, watch=["200-day average", "Realised price", "Weekly support band", "Net dollar liquidity"],
            confirm=[f"A daily close above the 200-day average ({usd(s200)}) after MVRV has been below 1", f"A weekly close above the support band ({usd(band)})" if band else "A weekly close above the support band", "Realised price rising over 30 days"],
            invalid=[f"A daily close below {usd(low)}"]),
         "base": dict(title="Bottoming takes time" if bear_now else "Uptrend with deep pullbacks", summary="Price is cheap against past cycles but still in a downtrend. Expect a wide range and retests rather than a straight recovery." if cheap and bear_now else "The trend decides until valuation reaches an extreme.",
            support=[x for x in bull if x["area"] in ("Valuation", "Miners", "Sentiment")] + [x for x in bear if x["area"] in ("Trend", "Holders")], against=[x for x in bull if x["area"] == "Trend"] or [dict(area="Sample size", text="This pattern rests on only five earlier episodes.")],
            watch=["MVRV", "Closing low", "200-day average"], confirm=[f"Closes stay between {usd(low)} and {usd(s200)}"] if bear_now else [f"Closes hold above {usd(s200)}"], invalid=[f"A daily close below {usd(low)} (bear case) or above {usd(s200)} (bull case)"] if bear_now else [f"A daily close below {usd(s200)}"]),
         "bear": dict(title="One more leg down" if bear_now else "The trend breaks", summary=f"After MVRV first fell below 1, price fell a further {falls[0]:.0f}% to {falls[-1]:.0f}% within a year in the {len(ep)} earlier episodes." if cheap else "A break of the long-term averages would reopen lower levels.",
            support=bear, against=bull, watch=["Closing low", "High-yield credit spread", "Broad dollar", "Realised price"], confirm=[f"A daily close below {usd(low)}"] if bear_now else [f"A daily close below {usd(s200)}"], invalid=[f"A daily close above the 200-day average ({usd(s200)})"] if bear_now else ["A new all-time high"])}
    return dict(stance=stance, confidence=conf, confidence_basis=f"{have} of 6 evidence areas available" + (f"; missing: {', '.join(missing).lower()}" if missing else "") + ("; the evidence conflicts" if clash else "") + ". This is a grade, not a probability.",
        price=p, as_of=obs["btc"]["as_of"], levels=dict(cycle_low=round(low, 2), cycle_low_date=str(lowd.date()), realised_price=round(rp) if rp else None, sma200=round(s200), sma365=round(s365), support_band=round(band) if band else None),
        evidence_for_upside=bull, evidence_for_downside=bear, missing=missing, scenarios=S)

# ---------- forecast ledger ----------
def score(ledger, price):
    """Checks each open forecast against daily closes. Rules: close_below / close_above / stays_above / stays_below / year_low_between."""
    for f in ledger:
        r = f.get("rule")
        if f["status"] != "open" or not r: continue
        w = price.loc[pd.Timestamp(f["made"]) + pd.Timedelta(days=1):f["due"]]
        if not len(w): continue
        done = price.index[-1] >= pd.Timestamp(f["due"]); t, L = r["type"], r["level"]
        hit = (w < L).any() if t in ("close_below", "stays_above") else (w > L).any()
        res = None
        if t in ("close_below", "close_above"): res = "correct" if hit else "wrong" if done else None
        else: res = "wrong" if hit else "correct" if done else None
        if res:
            day = w[(w < L) if t in ("close_below", "stays_above") else (w > L)]
            f.update(status=res, resolved=str((day.index[0] if hit else pd.Timestamp(f["due"])).date()), outcome=(f"Closed at ${day.iloc[0]:,.0f} on {day.index[0].date()}." if hit else f"Never happened. Closes ranged from ${w.min():,.0f} to ${w.max():,.0f}."))
    return ledger

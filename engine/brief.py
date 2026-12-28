"""The daily summary: where we are, the conditions, what we are looking for, where we think it is going.

It asks seven questions in the order Benjamin Cowen works through them: time, money, stocks and the economy, weekly trend,
value, crowd, altcoins. It informs only. The plans in swing.py and plan.py decide, and nothing here changes a signal. Its money checks are the main plan's.
Every sentence is built from today's numbers. The tests behind the odds are in the project's strategy review (27 December 2026).
"""
import json, math, os
import numpy as np, pandas as pd
from .collect import ROOT

# Bitcoin 91 days later by how many of the main plan's four money checks help, daily readings since 2019: (middle result %, share of times up %)
ODDS = {0: (-13, 20), 1: (2, 53), 2: (2, 53), 3: (26, 75), 4: (26, 75)}
FED = ["2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-11-17", "2028-01-26"]      # decision days, Fed release of 12 November 2026
MODEL = (2.837, 2.578, -.0241); MODEL_UNTIL = "2028-12-31"      # lowest line of Cowen's May 2026 price model; it breaks down after 2028
GOOD, MID, BAD = "good", "mixed", "bad"
usd = lambda v: f"${v:,.0f}"
day = lambda t: f"{pd.Timestamp(t).day} {pd.Timestamp(t):%B %Y}"
pc = lambda v: f"{v:+.0f}%".replace("+0%", "0%").replace("-0%", "0%")

def global_money(m):
    """Fed, European Central Bank and Bank of Japan balance sheets in $bn, less Treasury cash and reverse repos. Daily, carried forward."""
    k = ["fed_assets", "tga", "rrp", "ecb", "boj", "eurusd", "usdjpy"]
    if any(x not in m for x in k): return None
    d = pd.concat([m[x] for x in k], axis=1, keys=k).sort_index(); d = d.reindex(pd.date_range(d.index[0], d.index[-1])).ffill().dropna()
    return d.fed_assets - d.tga - d.rrp + d.ecb * d.eurusd + d.boj / d.usdjpy

def money_checks(m):
    """True means it helps Bitcoin. Each is a daily series, so the page can say since when."""
    out = {}
    if "dollar" in m:
        w = m["dollar"].resample("W").last().ffill()
        if len(w) >= 20: out["dollar"] = ((w < w.rolling(20).mean())[w.rolling(20).mean().notna()], w, w.rolling(20).mean())
    g = global_money(m)
    if g is not None and len(g) > 100:
        old = g.shift(91); out["global"] = ((g > old)[old.notna()], g, old)
    return out

def since(flag):
    f = flag.astype(bool); c = f != f.shift(); return f.index[c.values][-1]

def weeks(c):
    w = c.resample("W").last(); return w[w.index <= c.index[-1]]

def run_of(flag):
    """How many finished weeks in a row the flag has been true."""
    n = 0
    for x in reversed(list(flag)):
        if not x: break
        n += 1
    return n

def model_low(t):
    x = math.log((pd.Timestamp(t) - pd.Timestamp("2009-01-01")).days) - 7.9914; a, b, q = MODEL; return 10 ** (a + b * x + q * x * x)

def between(c, a, b):
    """Return from the last close before a to the last close up to b, if both are in the data."""
    a, b = pd.Timestamp(a), pd.Timestamp(b)
    if c.index[0] >= a or c.index[-1] < b: return None
    return (c.asof(b) / c.asof(a - pd.Timedelta(days=1)) - 1) * 100

def ago(s, days): return s.asof(s.index[-1] - pd.Timedelta(days=days))
def join(x): x = [str(i) for i in x]; return x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1]

YEAR = {3: ("the year after a bear market", "recovery"), 0: ("a halving year", "climb"), 1: ("a top year", "top"), 2: ("a bear market year", "fall")}

def say_main(x):
    if x["side"]: return f"{'Long' if x['side'] > 0 else 'Short'}, with a size of {abs(x['size']) * 100:.0f}% of the money."
    return "Stay in cash."

def build(price, metrics, pl, now, old=None, view=None, main=None):
    c = price.dropna(); t, p = c.index[-1], float(c.iloc[-1]); fresh = lambda k, n: k in metrics and len(metrics[k]) and (now.normalize() - metrics[k].index[-1]).days <= n
    m = {k: v.dropna() for k, v in metrics.items() if fresh(k, 90 if k in ("unemployment", "boj") else 21)}
    Q = []; missing = []
    def ask(q): Q.append(dict(q=q, checks=[]))
    def add(key, name, now_, side, text): Q[-1]["checks"].append(dict(key=key, name=name, now=now_, side=side, text=text))
    top = c.idxmax(); after = c.loc[top:]; low, lowd = float(after.min()), after.idxmin(); hi = float(c.max()); since_low = (t - lowd).days
    wk = weeks(c); b20 = pd.concat([wk.rolling(20).mean(), wk.ewm(span=21, adjust=False).mean()], axis=1).max(axis=1); a50 = wk.rolling(50).mean(); a200 = c.rolling(200).mean(); w200 = float(c.rolling(1400).mean().iloc[-1])
    band, y50, d200 = float(b20.iloc[-1]), float(a50.iloc[-1]), float(a200.iloc[-1]); over20, over50, under50 = run_of(wk > b20), run_of(wk > a50), run_of(wk < a50)
    yr = t.year; k4 = yr % 4; se = pl["time"]["season"]; owns = pl["position"]["owns"]; stage = pl["stage"]; comp = pl["compass"]; items = {i["name"]: i for g in (comp.get("indicators") or []) for i in g["items"]}
    num = lambda n: float(items[n]["value"].replace("%", "").replace("x", "").replace("+", "")) if n in items and items[n]["value"] not in ("", "No data") else None

    # 1. time
    ask("What time is it in the four-year cycle?")
    early = k4 == 3 and t.month <= 6; soft = k4 == 3 and 7 <= t.month <= 9
    side = GOOD if se == "bottoming" or early or k4 == 0 or (k4 == 1 and t.month < 10) or (k4 == 3 and t.month > 9) else BAD if se in ("falling", "topping") else MID
    add("season", "Season", {"bottoming": "Lows form now", "climbing": "Soft patch" if soft else "Climbing years", "topping": "Tops form now", "falling": "Bear market year"}[se], side,
        {"bottoming": "Past lows on daily closes came between November and January: in January 2015, December 2018 and November 2022.", "topping": "Past tops came between October and December: in 2013, 2017, 2021 and 2025.", "falling": "Past years like this one kept falling until late in the year.",
         "climbing": "Bitcoin fell in August in each past year like this one." if soft else "In past cycles, these years rose more than they fell."}[se])
    if stage not in ("wait",) and se != "topping": add("low", "Time since the low", f"{since_low} days", MID if since_low < 40 else GOOD, f"The lowest daily close since the top is {usd(low)}, on {day(lowd)}. A low is only certain long after it.")

    # 2. money
    ask("Is money getting easier or tighter?"); K = {x["key"]: x for x in main["money"]["checks"]} if main else {}; n = None; gap = None
    said = lambda k: K[k]["helps"] if k in K else None; have = lambda k: said(k) is not None and K[k]["now"] is not None; tone = lambda k: GOOD if said(k) else BAD
    if have("dollar"):
        x = K["dollar"]; gap = (x["was"] / x["now"] - 1) * 100
        add("dollar", "US dollar", f"{x['now']:.1f}, average {x['was']:.1f}", tone("dollar"), f"The broad dollar index is {'below' if x['helps'] else 'above'} its 20-week average. {'A weak dollar has helped Bitcoin.' if x['helps'] else 'In each of the last four bear years, Bitcoin fell more while the dollar was strong.'}")
    else: missing.append("the dollar")
    if have("global_money"):
        x = K["global_money"]; add("global", "Central bank money", f"${x['now'] / 1000:.1f} trillion", tone("global_money"), f"The money put out by the US, European and Japanese central banks is {'up' if x['helps'] else 'down'} from ${x['was'] / 1000:.1f} trillion three months ago. It started rising near each of the last three lows.")
    else: missing.append("central bank money")
    if have("conditions"):
        x = K["conditions"]; add("conditions", "Financial conditions", "Easier" if x["helps"] else "Tighter", tone("conditions"), f"The Chicago Fed's index of how easy it is to borrow and raise money has {'eased' if x['helps'] else 'tightened'} over three months.")
    else: missing.append("financial conditions")
    if have("two_year"):
        x = K["two_year"]; add("two_year", "2-year US interest rate", f"{x['now']:.2f}%", tone("two_year"), f"It was {x['was']:.2f}% three months ago. A falling rate has helped Bitcoin.")
    else: missing.append("the 2-year interest rate")
    if main and main["money"]["known"] == 4: n = main["money"]["helps"]
    group = None if n is None else 0 if n == 0 else 1 if n <= 2 else 2
    if "us2y" in m and "fed_funds" in m:
        d = m["us2y"].iloc[-1] - m["fed_funds"].iloc[-1]; w = "Rises expected" if d > .25 else "Cuts expected" if d < -.25 else "Little change expected"; nf = next((x for x in FED if x >= str(now.date())), None)
        add("rates", "What markets expect of the Fed", w, MID, f"The 2-year yield is {m['us2y'].iloc[-1]:.2f}% and the Fed's rate is {m['fed_funds'].iloc[-1]:.2f}%." + (f" The next Fed decision is on {day(nf)}." if nf else "") + " Cowen thinks Bitcoin tops when most people expect cuts, and bottoms when most expect rises.")

    # 3. stocks and economy
    ask("Are stocks and the economy holding up?"); st200w = None
    if "sp500" in m and len(m["sp500"]) >= 200:
        s = m["sp500"]; a = s.rolling(200).mean().iloc[-1]; ok = s.iloc[-1] > a; st200w = s.rolling(1000).mean().iloc[-1] if len(s) >= 1000 else None; st200w = None if st200w is not None and pd.isna(st200w) else st200w
        add("stocks", "US stocks", f"{s.iloc[-1]:,.0f}", GOOD if ok else BAD, f"The S&P 500 is {'above' if ok else 'below'} its 200-day average of {a:,.0f}, and {abs(s.iloc[-1] / s.max() - 1) * 100:.0f}% below its high. A large fall in stocks usually pulls Bitcoin down too.")
    else: missing.append("stocks")
    if "claims" in m and "unemployment" in m:
        s = m["claims"].rolling(4).mean().dropna(); up = (s.iloc[-1] / s.iloc[-52:].min() - 1) * 100; u = m["unemployment"].rolling(3).mean().dropna(); rise = u.iloc[-1] - u.iloc[-13:].min(); warn = up > 25 or rise >= .5
        add("economy", "Recession signs", "Yes" if warn else "None yet", BAD if warn else GOOD, f"Unemployment is {m['unemployment'].iloc[-1]:.1f}% and {m['claims'].iloc[-1] / 1000:,.0f},000 people filed new jobless claims in the latest week." + (" Both rising together is how recessions start." if warn else ""))
    if "hy_spread" in m:
        s = m["hy_spread"]; d = s.iloc[-1] - ago(s, 91); add("credit", "Company debt stress", f"{s.iloc[-1]:.2f} points", BAD if d > .5 else GOOD if d < 0 else MID, f"Risky companies pay this much more than the US government to borrow. It was {ago(s, 91):.2f} three months ago.")

    # 4. trend
    ask("Is the weekly trend up?")
    add("band", "20-week average", usd(band), GOOD if wk.iloc[-1] > band else BAD, f"The last weekly close was {'above' if wk.iloc[-1] > band else 'below'} it. In a bear market this line acts as a ceiling, and in a bull market as a floor.")
    add("y50", "50-week average", usd(y50), GOOD if wk.iloc[-1] > y50 else BAD, f"The last {over50 if over50 else under50} weekly close{'s were' if (over50 or under50) > 1 else ' was'} {'above' if over50 else 'below'} it. We wait for two in a row, because one close is often a false move.")
    add("d200", "200-day average", usd(d200), GOOD if p > d200 else BAD, f"The price is {abs(p / d200 - 1) * 100:.0f}% {'above' if p > d200 else 'below'} it.")

    # 5. value
    ask("Is Bitcoin cheap?"); mv = float(m["mvrv"].iloc[-1]) if "mvrv" in m else None
    v, r = comp["buy_votes"], comp["sell_votes"]; add("votes", "Our 17 indicators", f"{v} say cheap", GOOD if v >= 10 else BAD if r >= 5 else MID, f"{r} say expensive. The cycle plan buys at {comp['buy_needed']} or more cheap.")
    if mv is not None: add("mvrv", "Price against what holders paid", f"{mv:.2f} times", GOOD if mv < 1.2 else BAD if mv > 2.5 else MID, "Under 1 means the average holder is losing money. Past lows formed there, though price often fell further first." if mv < 1.2 else "Over 2.5 has been near past tops." if mv > 2.5 else "Between cheap and expensive.")
    else: missing.append("what holders paid")
    if str(t.date()) <= MODEL_UNTIL: q = model_low(t); add("model", "Long-run growth line", usd(q), GOOD if p < q else MID, f"The lowest line of Cowen's price model. The price is {abs(p / q - 1) * 100:.0f}% {'below' if p < q else 'above'} it. It can stay {'under it' if p < q else 'near it'} for months, so it is not a floor.")

    # 6. crowd
    ask("What is the crowd doing?")
    if "fear_greed" in m: f = m["fear_greed"].iloc[-1]; add("mood", "Fear & Greed", f"{f:.0f} of 100", GOOD if f < 25 else BAD if f > 75 else MID, "The crowd is very afraid, as it is near lows." if f < 25 else "The crowd is greedy, as it is near tops." if f > 75 else "No extreme.")
    if "volume" in m and len(m["volume"]) >= 28:
        s = m["volume"]; base = s.rolling(20).median().shift(1); x = (s / base).iloc[-8:]; hit = x.max() >= 2; add("volume", "Big sell-off", "Seen" if hit else "Not seen", MID, (f"The week ending {day(x.idxmax())} traded {x.max():.1f} times the normal amount. Past lows came with a week like that." if hit else "No week in the last two months traded twice the normal amount. Past lows came with a week like that."))
    if "stablecoins" in m: s = m["stablecoins"]; d = (s.iloc[-1] / ago(s, 91) - 1) * 100; add("stable", "Cash inside crypto", f"${s.iloc[-1]:,.0f} billion", MID, f"{'Up' if d > 0 else 'Down'} {abs(d):.0f}% in three months. Our tests found this says little about where Bitcoin goes next.")

    # 7. altcoins
    dom = num("Bitcoin dominance"); alt = num("Altcoin season")
    if dom is not None:
        ask("Bitcoin or other coins?"); add("dominance", "Bitcoin's share of crypto", f"{dom:.0f}%", MID, "Other coins usually lose against Bitcoin until money gets easy again. " + (f"Right now {alt:.0f}% of the big ones are beating it. " if alt is not None else "") + "We hold only Bitcoin.")
    Q = [q for q in Q if q["checks"]]; F = [x for q in Q for x in q["checks"]]; good = [x for x in F if x["side"] == GOOD]; bad = [x for x in F if x["side"] == BAD]

    # ---- where we are
    d1 = (p / c.iloc[-2] - 1) * 100; d7 = (p / c.iloc[-8] - 1) * 100; d30 = (p / c.iloc[-31] - 1) * 100
    word = {"buy_zone": "Buy", "buy_signal": "Buy", "hold": "Hold", "weak_patch": "Hold", "selling_season": "Get ready to sell", "sell_signal": "Sell", "wait": "Wait in cash"}[stage]
    dn = (1 - p / hi) * 100
    where = [f"Bitcoin closed at {usd(p)} on {day(t)}. That is {pc(d1)} on the day, {pc(d7)} on the week and {pc(d30)} on the month.",
             f"It is {dn:.0f}% below its record close of {usd(hi)}" + (f", and {(p / low - 1) * 100:.0f}% above the lowest close since then, {usd(low)} on {day(lowd)}." if since_low > 0 else ", and this is the lowest close since then.") if dn >= 1 else "It is at or near its record close.",
             (f"The main plan says: {say_main(main)} " if main else "") + f"The cycle plan says: {word}. {v} of the 17 indicators say cheap."]
    cheap_ = mv is not None and mv < 1.2; bottoming = p < y50 and (cheap_ or v >= 10); up = over50 >= 2
    phase = "sell" if stage in ("selling_season", "sell_signal") else "cash" if stage == "wait" else "up" if up else "bottom" if bottoming else "between"

    # ---- the conditions
    names = lambda L: join([x["name"][0].lower() + x["name"][1:] if not x["name"].startswith(("US ", "Fear", "20-", "50-", "200-")) else x["name"] for x in L])
    cond = [f"{len(good)} of the {len(F)} checks help Bitcoin, {len(bad)} hurt it and {len(F) - len(good) - len(bad)} are mixed or background."]
    if n is not None: cond.append(f"Money is {('tight', 'mixed', 'getting easier')[group]}: {('none', 'one', 'two', 'three', 'all four')[n]} of the {'' if n == 4 else 'four '}money checks help{'s' if n == 1 else ''}, as of Sunday {day(main['money']['week'])}.".replace("all four of the money checks", "all four money checks"))
    cond.append("Bitcoin is cheap, but the trend is still down." if bottoming and not up else "The trend is up." if up and p > d200 else "The trend is up but weakening." if up else "The trend is mixed." if p > d200 or over20 else "The trend is down.")

    # ---- what we are looking for
    look = []; L = lambda done, what, why: look.append(dict(done=bool(done), what=what, why=why))
    if main:
        up_ = main["above"]; L(up_, f"A daily close above {usd(main['average'])}", f"The 50-day average, where the main plan can go long. The price is {abs(main['gap_pct']):.0f}% {'above' if up_ else 'below'} it.")
        if n is not None: L(n >= 1, "At least one money check that helps", f"{n} of 4 now. The main plan needs one to go long, and none to go short.")
    if phase in ("bottom", "between"):
        L(since_low >= 40, f"The low at {usd(low)} to hold for 40 days", f"It has held for {since_low}. A daily close below it means the low is not in.")
        if gap is not None: L(gap > 0, "The dollar under its 20-week average", "Done." if gap > 0 else f"It needs to fall about {abs(gap):.1f}% from here. After the last three lows this was a better time to buy than the cycle plan's first signal.")
        if have("global_money"): L(said("global_money"), "Central bank money rising over three months", "This turned near each of the last three lows.")
        L(over20 >= 2, f"Two weekly closes above {usd(band)}", "The 20-week average. After the last three lows it took 62 to 165 days.")
        L(over50 >= 2, f"Two weekly closes above {usd(y50)}", "The 50-week average. Then the bear market is probably over. In 2026 a rise to 9% above it still failed, so 15% above it would be better proof.")
    elif phase == "up":
        L(group == 2, "Easy money: at least three of the four checks helping", "This has come with Bitcoin's best stretches.")
        L(under50 >= 2, f"Warning: two weekly closes below {usd(y50)}", "The 50-week average. On its own this has been a poor time to sell, so it is a warning, not a sell.")
        L(pl["heat"].get("days_ago") is not None, "Warning: a very hot market", "Price at 1.8 times its 200-day average. The cycle plan then sells half if the price drops below its 50-day average.")
        L(False, f"October to December {pl['time']['selling_start'][:4]}", "The cycle plan sells everything then, whatever the mood.")
    elif phase == "sell": L(False, "The weekly trend to break", f"A daily close below {usd(pl['trend']['breaks_below'])}. If it does not come, the cycle plan sells on 31 December."); L(False, "Excitement everywhere", "It may not come. The 2025 top was quiet, and that is why the cycle plan sells by date.")
    else:
        L(v >= 10, f"{comp['buy_needed']} of the 17 indicators saying cheap", f"{v} do now."); L(mv is not None and mv < 1, "The average holder losing money", "Past lows formed with this below 1." if mv is None else f"It is at {mv:.2f} times cost now. Past lows formed below 1.")
        L(se == "bottoming", "November to January of a bear market year", "Past lows came in those months."); L(any(x["key"] == "volume" and x["now"] == "Seen" for x in F), "A week of very heavy selling", "Past lows came with one.")
    nf = next((x for x in FED if x >= str(now.date())), None); dates = []
    if nf: dates.append(dict(date=nf, what="Fed interest rate decision"))
    if pl["time"]["selling_start"] > str(now.date()): dates.append(dict(date=pl["time"]["selling_start"], what="The cycle plan's selling season starts"))

    # ---- where we think it is going
    go = []; G = lambda span, view_, why: go.append(dict(span=span, view=view_, why=why))
    if n is not None:
        a, b = ODDS[n]; why = f"Since 2019, with this much help from money, the typical result three months later was {pc(a)}, and Bitcoin was higher {b}% of the time."
        head = {0: "Weak or sideways", 1: "No clear direction", 2: "More likely up"}[group]
        if phase == "bottom": head = {0: "Choppy, and it could test the low again", 1: "Building a base", 2: "A recovery has a real chance"}[group]
        if phase == "sell": head = "Do not count on more gains"; why = "This is when past tops formed. " + why
    else: head, why = "No view today", "Not all four money checks could be read."
    if phase in ("bottom",) and owns:
        fall = [x["fell_further_pct"] for x in pl["trades"] if x["side"] == "buy" and x.get("complete")]
        if fall: b0 = pl["position"]["price"]; why += f" After the cycle plan's {len(fall)} earlier buys the price fell another {min(fall)}% to {max(fall)}%, which this time would mean about {usd(round(b0 * (1 - max(fall) / 100), -3))} to {usd(round(b0 * (1 - min(fall) / 100), -3))}."
    G("Next three months", head, why)
    Y = yr if t.month < 10 else yr + 1; name, typ = YEAR[Y % 4]; past = [(y, between(c, f"{y}-01-01", f"{y}-12-31"), between(c, f"{y}-08-01", f"{y}-08-31")) for y in range(Y - 12, Y, 4)]; past = [x for x in past if x[1] is not None]
    if past:
        res = join([f"{pc(x[1])} in {x[0]}" for x in past]); aug = [x[2] for x in past]
        say = {"recovery": "A recovery year, with a weak late summer", "climb": "A climbing year with sharp drops", "top": "The top year: strong, then dangerous from October", "fall": "A falling year, with the low late in it"}[typ]
        G(f"The year {Y}", say, f"It is {name}. Past ones ended {res}." + (f" August fell in all {len(aug)}, so keep some money for August to October." if typ == "recovery" and all(x < 0 for x in aug) else "") + (" The cycle plan sells between October and December." if typ == "top" else "") + f" Only {len(past)} cases.")
    ty = int(pl["time"]["selling_start"][:4])
    if Y != ty and str(t.date()) < pl["time"]["selling_start"]: G(f"By late {ty}", "The next top", "The last four tops came late in 2013, 2017, 2021 and 2025. Gains shrink each time: 112 times from low to top, then 21, then 8. Expect less than 8 this time.")
    wrong = f"A daily close below {usd(low)} would mean the low is not in." if phase in ("bottom", "between") else f"Two weekly closes below {usd(y50)}." if phase == "up" else "A new record close after the cycle plan has sold." if phase == "cash" else "A strong rise that carries on after 31 December."
    if st200w is not None and phase in ("bottom", "between"): wrong += f" The main danger is stocks: a fall of about {(1 - st200w / m['sp500'].iloc[-1]) * 100:.0f}% would take the S&P 500 to its 200-week average, and Bitcoin would probably fall with it."

    # ---- what changed since the day before
    today = str(t.date()); sides = {x["key"]: x["side"] for x in F}; prev = None
    if old: prev = dict(date=old["as_of"], sides=old["sides"], votes=old["votes"]) if old["as_of"] < today else old.get("before")
    changed = []
    if prev:
        for x in F:
            o = prev["sides"].get(x["key"])
            if o and o != x["side"]: changed.append(f"{x['name']} now {dict(good='helps', bad='hurts', mixed='is mixed')[x['side']]}. It {dict(good='helped', bad='hurt', mixed='was mixed')[o]} the day before.")
        if prev["votes"] != v: changed.append(f"{v} indicators say cheap, against {prev['votes']} the day before.")
    lead = {"bottom": "Bitcoin is cheap and may be near its low, but ", "between": "Bitcoin is neither cheap nor in an uptrend, and ", "up": ("The trend is up, and " if p > d200 else "The trend is up but weakening, and "), "sell": "This is when tops form, and ", "cash": "The cycle plan is out and waiting, and "}[phase] + {0: "money is still tight.", 1: "money is only partly helping.", 2: "money is getting easier.", None: "the money checks could not be read."}[group]
    if phase == "bottom" and group == 2: lead = "Bitcoin is cheap, and money is getting easier. This is the best mix for a low."
    if view and (now.normalize() - pd.Timestamp(view["as_of"])).days > 45: view = None      # an old opinion is not shown as a current one
    return dict(updated=now.strftime("%Y-%m-%d %H:%M UTC"), as_of=today, lead=lead, phase=phase, money=n, where=where, conditions=cond, counts=dict(good=len(good), bad=len(bad), mixed=len(F) - len(good) - len(bad)), questions=Q,
        looking=look, dates=dates, going=go, wrong=wrong, changed=changed, missing=missing, sides=sides, votes=v, before=prev, cowen=view)

def write(price, metrics, pl, now, main=None):
    p = f"{ROOT}/data/brief.json"; old = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None; q = f"{ROOT}/research/cowen_view.json"
    b = build(price, metrics, pl, now, old, json.load(open(q, encoding="utf-8")) if os.path.exists(q) else None, main)
    with open(p, "w", encoding="utf-8") as f: json.dump(b, f, indent=1, ensure_ascii=False, default=lambda x: x.item())
    return b

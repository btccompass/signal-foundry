"""The early exit: a test on paper for the cycle plan. It guards against a top that comes before that plan expects one.

  SELL  after a year of owning Bitcoin, when a daily close is under the 350-day (50-week) average and neither money check helps:
        the broad dollar index is not under its 20-week average, and central bank money is not above its level 91 days ago.
  BUY   when both money checks help, or at 10 buy votes. The plan's own sale in the selling season stays as it is.
While it is out it follows the plan's short rule. Decided at a daily close, carried out at the next one, like everything else.
Each day's decision is written once to data/safety.json and never changed, because the money figures are revised later.
"""
import json, os
import numpy as np, pandas as pd
from . import plan, validate as V
from .brief import money_checks

MIN_DAYS, AVERAGE = 365, 350
FRESH = dict(boj=90)                     # days a figure may be old before it is ignored; 21 for the rest

def helps(metrics, now):
    """(dollar, central bank money). True helps, False does not, None could not be read."""
    m = {k: v.dropna() for k, v in metrics.items() if len(v) and (now.normalize() - v.index[-1]).days <= FRESH.get(k, 21)}
    k = money_checks(m); return tuple(bool(k[x][0].iloc[-1]) if x in k else None for x in ("dollar", "global"))

def replay(c, own, votes, up, decide, season=plan.selling_season):
    """What the account holds after each close. `decide(i, state)` returns 'out', 'in' or None; `state` says what is possible that day."""
    O, val, T = own.values > 0, votes.value.values, up.values; hold = np.zeros(len(c), bool); out = False; days = 0; pend = None; did = {}
    for i, t in enumerate(c.index):
        if pend == "out": out = True
        elif pend == "in": out = False
        elif pend == "votes": out, days = False, 0
        fresh = O[i] and not (i and O[i - 1]); pend = None
        if fresh: out, days = False, 0                         # the plan itself bought: everything starts again
        hold[i] = O[i] and not out
        if not O[i]: out, days = False, 0; continue
        days += 1; s = season(t)
        if s and (T[i] == 0 or (t.month, t.day) == (12, 31) and season is plan.selling_season): continue      # the plan sells at the next close
        if out and val[i] >= plan.BUY_VOTES: pend = "votes"
        else:
            pend = decide(i, dict(out=out, days=days)); pend = pend if pend == ("in" if out else "out") else None
        if pend: did[i] = "in" if pend == "votes" else pend
    return pd.Series(hold, c.index), did, out, days

def rule(state, close, average, dollar, money):
    """The rule for one day. A figure that could not be read never triggers a sale."""
    if state["out"]: return "in" if dollar and money else None
    return "out" if state["days"] > MIN_DAYS and close < average and dollar is False and money is False else None

def build(price, metrics, now, final=True):
    c, votes, up, *_ = plan.load(); own, *_ = plan.simulate(c, votes, up); full = V.load().close; avg = full.rolling(AVERAGE).mean().reindex(c.index)
    p = f"{plan.ROOT}/data/safety.json"; days = {}
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f: days = json.load(f)
    n = len(c) - 1; dollar, money = helps(metrics, now); today = str(c.index[n].date())
    def decide(i, state):
        d = str(c.index[i].date())
        if d in days: return days[d]["decision"]
        return rule(state, c.iloc[i], avg.iloc[i], dollar, money) if i == n else None          # a day nobody recorded decides nothing
    hold, did, out, owned = replay(c, own, votes, up, decide)
    if final and today not in days:
        days[today] = dict(decision=did.get(n), close=round(float(c.iloc[n]), 2), average=round(float(avg.iloc[n]), 2), dollar_helps=dollar, money_helps=money, written=now.strftime("%Y-%m-%d %H:%M UTC"))
        with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(days, f, indent=1)
        os.replace(p + ".tmp", p)
    h = hold.astype(float); half = plan.simulate_trim(c, h, full, plan.heat(full).reindex(c.index).hot)[1]; sh = plan.simulate_short(c, h, full.rolling(plan.SHORT_AVERAGE).mean())[1]
    if own.iloc[n] and not out: can = str((c.index[n] + pd.Timedelta(days=max(1, MIN_DAYS + 1 - owned))).date())
    else: can = None
    return dict(own=bool(hold.iloc[n]), half=bool(hold.iloc[n] and half), short=bool(not hold.iloc[n] and sh), out=bool(out), next=did.get(n), can_act_from=can,
        average=round(float(avg.iloc[n]), 2), under=bool(c.iloc[n] < avg.iloc[n]), dollar_helps=dollar, money_helps=money)

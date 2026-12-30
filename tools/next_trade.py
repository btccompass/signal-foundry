"""How far the swing plan is from its next trade, as plain numbers. Reads the newest data and changes nothing.  python3 tools/next_trade.py"""
import json, os, sys
import numpy as np, pandas as pd
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
from engine import swing as S, validate as V
LOWS = ("2015-01-14", "2018-12-15", "2022-11-21"); LASTING = 14          # the lows of the last three big falls; a long that stayed open two weeks or more counts as lasting

def path(last50, step, days=400):
    """If the price moves `step` a day from now: the average in 14 and 30 days, and the days until a close on the other side of the average."""
    x = list(last50); above = x[-1] > np.mean(x); hit = None; out = {}
    for i in range(1, days + 1):
        x.append(x[-1] * (1 + step)); a = float(np.mean(x[-50:]))
        if i in (14, 30): out[f"average_in_{i}_days"] = round(a)
        if hit is None and (x[-1] > a * 1.0002) != above and abs(x[-1] / a - 1) > .0002: hit = i
    return dict(out, days_until_it_crosses=hit)

def main():
    read = lambda n: json.load(open(f"{ROOT}/data/{n}")); m, pl = read("main.json"), read("plan.json"); full = V.load().close
    d = S.signal(full.loc[pl["chart"]["start"]:pl["as_of"]], full, pl["chart"]["plan"], S.weeks()).loc[S.START:]; p, av = d.close, d.average; day = p.index[-1]
    longs = [t for t in m["trades"] if t["side"] > 0]; after = []
    for low in LOWS:
        L = pd.Timestamp(low); n = [t for t in longs if pd.Timestamp(t["start"]) > L]; keep = [t for t in n if t["end"] and (pd.Timestamp(t["end"]) - pd.Timestamp(t["start"])).days >= LASTING]
        gone = lambda t: (pd.Timestamp(t["start"]) - L).days; after.append(dict(low=low, first_long=n[0]["start"], first_after_days=gone(n[0]), lasting_long=keep[0]["start"], lasting_after_days=gone(keep[0])))
    top = p.idxmax(); low = p[top:].idxmin(); M = m["money"]; signs = {c["key"]: dict(helps=c["helps"], now=c["now"], compared_with=c["was"], difference=None if c["now"] is None or c["was"] is None else round(c["now"] - c["was"], 3), rule="helps when higher" if c["key"] == "global_money" else "helps when lower") for c in M["checks"]}
    look = lambda i: dict(date=str(p.index[i].date()), close=round(float(p.iloc[i])), average=round(float(av.iloc[i])), price_against_average_pct=round(float(p.iloc[i] / av.iloc[i] - 1) * 100, 1), if_flat_crosses_on=(lambda q: None if q is None else str((p.index[i] + pd.Timedelta(days=q)).date()))(path(p.iloc[:len(p) + i + 1].tail(50), 0)["days_until_it_crosses"]))
    r3 = next(r for r in m["sizes"]["rows"] if r["times"] == 3); trade = next((t for t in m["trades"] if not t["end"]), None)
    return dict(as_of=m["as_of"], final=m["ready"], holds={1: "long", -1: "short", 0: "cash"}[m["side"]], why=m["why"], since=m["since"], size_now=r3["now"], size_if_it_opened=r3["next"], open_trade=trade and {k: trade[k] for k in ("start", "side", "price")},
        today=look(-1), yesterday=look(-2), a_week_ago=look(-8), if_the_price_moves={n: path(p.tail(50), s) for n, s in (("falls 0.3% a day", -.003), ("stays flat", 0.0), ("rises 0.3% a day", .003))},
        money_signs=signs, signs_helping_now=M["helps"], next_sunday=M["next"], sizes_note="1 money sign is enough for a long, 0 are needed for a short", shorts_blocked_because_cheap=m["cycle_blocks"]["shorts"], longs_blocked_because_hot=m["cycle_blocks"]["longs"], indicators_saying_cheap=pl["compass"]["buy_votes"], cheap_needed_to_block_shorts=pl["compass"]["buy_needed"],
        lowest_close_since_the_top=dict(date=str(low.date()), close=round(float(p[low])), days_ago=(day - low).days), after_the_last_three_lows=after, same_timing_as_before_would_be={k: [str((low + pd.Timedelta(days=f(a[k + "_after_days"] for a in after))).date()) for f in (min, max)] for k in ("first", "lasting")})

if __name__ == "__main__": print(json.dumps(main(), indent=1))

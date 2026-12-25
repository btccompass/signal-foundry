"""Historical testing. Rules that keep it honest:
- a signal seen at the close of day t is filled at the close of day t+1 (never the same bar)
- every strategy and buy-and-hold use the same dates and pay the same costs
- walk-forward: a parameter is chosen only on data before the year it is tested on
- on-chain history is today's revised version, not what was visible at the time
"""
import json, os
import numpy as np, pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COST = 0.0015            # 0.10% fee + 0.05% slippage, each side
DEV_START, OOS_START = "2013-01-01", "2019-01-01"

def load():
    d = pd.read_csv(f"{ROOT}/data/history/btc_daily.csv", parse_dates=["date"]).set_index("date")
    return d[~d.index.duplicated(keep="last")].sort_index()

def run(close, want, start, end=None):
    """want: 1/0 desired position decided at each close. Returns metrics on [start, end]."""
    pos = want.astype(float).shift(1).fillna(0)           # filled one close later
    ret = close.pct_change().fillna(0)
    held = pos.shift(1).fillna(0)                         # return earned by the position already on
    c, h, p = ret.loc[start:end], held.loc[start:end], pos.loc[start:end]
    turn = p.diff().abs().fillna(p.iloc[0])
    net = (1 + h * c) * (1 - turn * COST) - 1
    eq = (1 + net).cumprod(); yrs = max((c.index[-1] - c.index[0]).days / 365.25, .01)
    trades, entry = [], None
    for i in range(len(p)):
        if turn.iloc[i] and p.iloc[i] and entry is None: entry = eq.iloc[i]
        elif turn.iloc[i] and not p.iloc[i] and entry is not None: trades.append(eq.iloc[i] / entry - 1); entry = None
    w = [t for t in trades if t > 0]; l = [-t for t in trades if t <= 0]
    dd = np.sqrt((np.minimum(net, 0) ** 2).mean())
    return dict(start=str(c.index[0].date()), end=str(c.index[-1].date()),
        total_return_pct=round((eq.iloc[-1] - 1) * 100, 1), cagr_pct=round((eq.iloc[-1] ** (1 / yrs) - 1) * 100, 1),
        max_drawdown_pct=round((eq / eq.cummax() - 1).min() * 100, 1),
        sharpe=round(net.mean() / net.std() * 365 ** .5, 2) if net.std() else None,
        sortino=round(net.mean() / dd * 365 ** .5, 2) if dd else None,
        closed_trades=len(trades), win_rate_pct=round(100 * len(w) / len(trades), 1) if trades else None,
        profit_factor=round(sum(w) / sum(l), 2) if l and sum(l) else None,
        exposure_pct=round(h.mean() * 100, 1))

def latch(buy, sell):
    """Stay long after a buy until a sell, and vice versa."""
    s = pd.Series(np.where(sell, 0.0, np.where(buy, 1.0, np.nan)), index=buy.index)
    return s.ffill().fillna(0)

def strategies(d):
    c, m = d.close, d.mvrv
    sma = lambda n: c.rolling(n).mean()
    ema = lambda n: c.ewm(span=n, adjust=False).mean()
    wk = c.resample("W").last(); band = pd.concat([wk.rolling(20).mean(), wk.ewm(span=21, adjust=False).mean()], axis=1)
    hi = band.max(axis=1).reindex(c.index, method="ffill"); lo = band.min(axis=1).reindex(c.index, method="ffill")
    return {
     "buy_hold": ("Buy and hold", "Benchmark", pd.Series(1.0, c.index)),
     "sma200": ("Price above 200-day average", "Common trend rule", (c > sma(200)) * 1.0),
     "sma365": ("Price above 365-day average", "CryptoQuant's bull/bear divider", (c > sma(365)) * 1.0),
     "ema50_200": ("50-day EMA above 200-day EMA", "Common trend rule", (ema(50) > ema(200)) * 1.0),
     "support_band": ("Weekly support band (20w SMA / 21w EMA)", "Popularised by Benjamin Cowen", latch(c > hi, c < lo)),
     "donchian": ("Break of 55-day high, exit at 20-day low", "Classic breakout", latch(c > c.rolling(55).max().shift(1), c < c.rolling(20).min().shift(1))),
     "mvrv_band": ("Buy MVRV below 1, sell above 3", "On-chain value rule", latch(m < 1, m > 3)),
     "sma200_mvrv": ("Above 200-day average and MVRV below 3", "Trend plus value", ((c > sma(200)) & (m < 3)) * 1.0),
    }

def walk_forward(d, grid=(50, 100, 150, 200, 250, 300, 365), first=2016):
    """Choose the moving-average length on all earlier data, then trade the next year with it."""
    c = d.close; want = pd.Series(0.0, c.index); picks = {}
    for y in range(first, c.index[-1].year + 1):
        tr_end = f"{y-1}-12-31"
        best = max(grid, key=lambda n: run(c, (c > c.rolling(n).mean()) * 1.0, DEV_START, tr_end)["sharpe"])
        picks[y] = best; ix = c.loc[str(y)].index
        want.loc[ix] = (c > c.rolling(best).mean()).loc[ix] * 1.0
    return picks, run(c, want, f"{first}-01-01"), run(c, pd.Series(1.0, c.index), f"{first}-01-01")

def first_below(m, level=1.0, gap=180):
    """First day of each spell below `level`, ignoring re-entries within `gap` days of the last one."""
    out, last = [], None
    for t, v in m.dropna().items():
        if v < level:
            if last is None or (t - last).days > gap: out.append(t)
            last = t
    return out

def unbroken(m):
    """The part of the on-chain series with no missing days."""
    m = m.loc[m.first_valid_index():]; gap = m[m.isna()]
    return m if not len(gap) else m.loc[:gap.index[0] - pd.Timedelta(days=1)]

def mvrv_episodes(d):
    """Only episodes with a full year of prices afterwards, so the current one is not counted as history."""
    c, m = d.close, unbroken(d.mvrv); sma = c.rolling(200).mean(); rows = []
    for t in first_below(m):
        p = c[t]; f = c.loc[t:]
        if len(f) < 366: continue
        nxt = lambda n: round((f.iloc[n] / p - 1) * 100, 1) if len(f) > n else None
        low = f.iloc[:366].min(); above = f[(f > sma.loc[t:]) & (f.index > t)]
        rows.append(dict(entered=str(t.date()), price=round(p, 2), further_fall_pct=round((low / p - 1) * 100, 1),
            days_to_low=int((f.iloc[:366].idxmin() - t).days), ret_90d_pct=nxt(90), ret_180d_pct=nxt(180), ret_365d_pct=nxt(365),
            days_to_close_above_200d=int((above.index[0] - t).days) if len(above) else None))
    return rows

def confirm_test(d):
    """Does waiting for a close above the 200-day average after MVRV < 1 avoid false starts?"""
    c = d.close; sma = c.rolling(200).mean(); rows = []
    for e in mvrv_episodes(d):
        if e["days_to_close_above_200d"] is None: continue
        t = pd.Timestamp(e["entered"]) + pd.Timedelta(days=e["days_to_close_above_200d"]); f = c.loc[t:]
        low = c.loc[e["entered"]:t].min()
        rows.append(dict(entered=e["entered"], confirmed=str(t.date()), price=round(c[t], 2),
            above_low_pct=round((c[t] / low - 1) * 100, 1), worst_next_365d_pct=round((f.iloc[:366].min() / c[t] - 1) * 100, 1),
            ret_365d_pct=round((f.iloc[365] / c[t] - 1) * 100, 1) if len(f) > 365 else None,
            low_later_broken=bool(f.iloc[:366].min() < low)))
    return rows

def cycles(d):
    c = d.close; rows = []
    for a, b, nxt in (("2011-01-01", "2012-06-01", "2014-06-01"), ("2013-06-01", "2015-12-31", "2018-06-01"),
                      ("2017-06-01", "2019-06-01", "2021-12-31"), ("2021-06-01", "2023-06-01", "2025-12-31"), ("2025-01-01", "2027-12-31", None)):
        s = c.loc[a:b]; top = s.idxmax(); lo = c.loc[top:b].idxmin()
        rows.append(dict(top=str(top.date()), top_price=round(c[top], 2), low=str(lo.date()), low_price=round(c[lo], 2),
            drawdown_pct=round((c[lo] / c[top] - 1) * 100, 1), days_top_to_low=int((lo - top).days),
            next_top_multiple=round(c.loc[lo:nxt].max() / c[lo], 1) if nxt else None, status="complete" if nxt else "low so far"))
    return rows

def s2f_test(d):
    """Fit log(price) on log(stock-to-flow) with data up to PlanB's March 2019 paper, then look at the years after."""
    x = d[["close", "s2f"]].dropna(); x = x[x.s2f > 0]; tr = x.loc[:"2019-03-22"]
    b, a = np.polyfit(np.log(tr.s2f), np.log(tr.close), 1); fit = np.exp(a + b * np.log(x.s2f))
    r2 = np.corrcoef(np.log(tr.s2f), np.log(tr.close))[0, 1] ** 2
    ys = {str(y): dict(model=round(fit.loc[str(y)].iloc[-1]), actual=round(x.close.loc[str(y)].iloc[-1])) for y in range(2019, x.index[-1].year + 1)}
    te = np.log(x.close.loc["2019-03-23":]); e = te - np.log(fit.loc["2019-03-23":])
    return dict(in_sample_r2=round(r2, 2), out_of_sample_r2=round(1 - (e ** 2).sum() / ((te - te.mean()) ** 2).sum(), 2), year_end=ys)

def main():
    d = load(); S = strategies(d); on = unbroken(d.mvrv).index[-1]
    out = dict(generated_from=f"{d.index[0].date()} to {d.index[-1].date()}", cost_per_side_pct=COST * 100, strategies=[])
    for k, (name, origin, want) in S.items():
        end = on if "mvrv" in k else None     # daily on-chain history stops here
        out["strategies"].append(dict(id=k, name=name, origin=origin, status="historical backtest, out-of-sample period checked; not paper or live traded",
            development=run(d.close, want, DEV_START, "2018-12-31"), out_of_sample=run(d.close, want, OOS_START, end),
            out_of_sample_benchmark=run(d.close, S["buy_hold"][2], OOS_START, end)))
    p, wf, bh = walk_forward(d); out["walk_forward"] = dict(rule="Price above N-day average; N re-chosen each January on past data only", chosen_n=p, result=wf, buy_hold=bh)
    out.update(mvrv_below_1_episodes=mvrv_episodes(d), waiting_for_200d_confirmation=confirm_test(d), cycles=cycles(d), stock_to_flow_test=s2f_test(d))
    out["limitations"] = ["One asset and only four or five cycles: every cycle statistic has a tiny sample.",
        "The rules were already famous when tested, so even the 'out-of-sample' years are partly known to whoever chose them.",
        "Daily closing prices only: intraday lows were deeper than shown.", "On-chain history is revised data, not a point-in-time record.",
        "No tax, funding or custody costs. Cash earns nothing."]
    json.dump(out, open(f"{ROOT}/data/strategies.json", "w"), indent=1, default=lambda o: o.item()); return out

if __name__ == "__main__":
    o = main()
    for s in o["strategies"]:
        a, b = s["development"], s["out_of_sample"]; print(f"{s['id']:13} DEV cagr {a['cagr_pct']:6} dd {a['max_drawdown_pct']:6} sh {a['sharpe']} | OOS {b['end']} cagr {b['cagr_pct']:6} dd {b['max_drawdown_pct']:6} sh {b['sharpe']} n {b['closed_trades']} | BH cagr {s['out_of_sample_benchmark']['cagr_pct']} dd {s['out_of_sample_benchmark']['max_drawdown_pct']} sh {s['out_of_sample_benchmark']['sharpe']}")
    for k in ("walk_forward", "mvrv_below_1_episodes", "waiting_for_200d_confirmation", "cycles", "stock_to_flow_test"):
        print(k); v = o[k]; [print("  ", r) for r in v] if isinstance(v, list) else print("  ", v)

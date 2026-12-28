"""Daily run: collect, detect changes, update thesis, score forecasts, write everything to files.  python run.py [--offline]"""
import csv, json, os, sys
import pandas as pd
import trader
from engine import brief, collect, intel, plan, safety, swing, validate

R = collect.ROOT
def J(p, default=None):
    if not os.path.exists(f"{R}/{p}"): return default
    with open(f"{R}/{p}", encoding="utf-8") as f: return json.load(f)
def W(p, o):
    with open(f"{R}/{p}", "w", encoding="utf-8") as f: f.write(json.dumps(o, indent=1, ensure_ascii=False, allow_nan=False, default=lambda x: x.item()))
FIELDS = ["collected", "as_of", "metric", "value", "previous", "unit", "direction", "percentile_4y", "quality", "source", "significance"]

def main(offline=False, now=None):
    now = now or pd.Timestamp.now(tz="UTC").tz_localize(None)
    hist = pd.read_csv(f"{R}/data/history/btc_daily.csv", dtype={"date": str}).set_index("date"); status = {}; src = "Binance"
    if offline:
        metrics = {k: collect._series(v.items()) for k, v in J("data/history/recorded_metrics.json", {}).items()}
        status = {k: "recorded reading, not collected by this run" for k in metrics}; news = []
    else:
        metrics, status = collect.collect_all(); news = collect.headlines()
        try:
            src, s = collect.btc_price(pd.Timestamp(hist.index[-1]) - pd.Timedelta(days=3), now); status["btc"] = f"ok ({src})"
            for t, v in s.items():
                k = str(t.date())
                if k in hist.index and abs(v / hist.at[k, "close"] - 1) > .05: status["btc"] = f"ok ({src}), but it disagrees with stored prices by over 5% on {k}; stored price kept"; continue
                hist.loc[k, ["close", "src"]] = [v, src]
        except Exception as e: status["btc"] = f"failed: {e}"
        for k in ("mvrv", "puell"):                       # fill on-chain days the original dataset does not have
            if k in metrics:
                m = metrics[k]; m = m[m.index.strftime("%Y-%m-%d").isin(hist.index)]; ix = m.index.strftime("%Y-%m-%d"); gap = hist.loc[ix, k].isna().values
                hist.loc[ix[gap], k] = m.values[gap]
        hist = hist.sort_index(); hist.to_csv(f"{R}/data/history/btc_daily.csv")
    price = hist["close"].astype(float).copy(); price.index = pd.to_datetime(price.index)
    old = J("data/latest.json") or {}
    obs = intel.observations(price, src.title(), metrics, now)
    if old.get("mode") == "recorded" and not offline: old = {}       # the recorded starter snapshot is not a baseline
    if not os.path.exists(f"{R}/data/strategies.json") or (now.weekday() == 6 and now.hour == 5 and not offline): validate.main()
    research = J("data/strategies.json")
    series = {**{k: v[2] for k, v in intel.price_series(price).items()}, **metrics}
    th = intel.thesis(obs, price, series, research)
    if not offline:
        try: status["compass"] = plan.update_compass()
        except Exception as e: status["compass"] = f"failed: {str(e)[:80]}"
    pl = plan.build(now); curve = pl.pop("_curve"); before = J("data/plan.json") or {}; was = J("data/main.json") or {}; main_plan = was
    if before.get("live"): pl["live"] = before["live"]     # live.py refreshes this next
    W("data/plan.json", pl)
    fresh = pl["compass"]["as_of"] == pl["as_of"] or now.hour >= 12      # the tracker writes about an hour after the close; the logs wait for it
    try: main_plan = swing.build(metrics, pl, now, curve); W("data/main.json", main_plan); status["main_plan"] = "ok" + (f" ({main_plan['note']})" if main_plan["note"] else "")
    except Exception as e: status["main_plan"] = f"failed: {type(e).__name__} {str(e)[:80]}"; main_plan = None
    if not offline and main_plan and main_plan["ready"] and str(status.get("btc", "")).startswith("ok"): swing.log(main_plan)
    if not offline:                                        # the daily summary informs only, so a fault in it must not stop the plan
        try: brief.write(price, metrics, pl, now, main_plan)
        except Exception as e: status["summary"] = f"failed: {type(e).__name__} {str(e)[:80]}"
    if not offline and fresh and str(status.get("btc", "")).startswith("ok"): plan.log(pl); plan.log_extra(pl)
    if not offline:                                        # the paper accounts follow the plan; a fault is reported by the run failing, after everything is saved
        pl["main"] = main_plan
        try: pl["safety"] = safety.build(price, metrics, now, fresh); status["early_exit"] = "ok"
        except Exception as e: status["early_exit"] = f"failed: {type(e).__name__} {str(e)[:80]}"
        try: trader.run(pl, now); status["live_test"] = "ok"
        except Exception as e: status["live_test"] = f"failed: {type(e).__name__} {str(e)[:80]}"
    ch = intel.changes(obs, series, old.get("observations"), th["stance"], old.get("thesis", {}).get("stance"))
    if before.get("stage") and before["stage"] != pl["stage"]: ch.insert(0, dict(level="high", metric="plan", text=f"The cycle plan moved to a new stage: {pl['headline']}"))
    if main_plan and was and was.get("side") != main_plan["side"]: ch.insert(0, dict(level="high", metric="main_plan", text=f"The main plan changed to {swing.NAME[main_plan['side']]}"))
    ledger = intel.score(J("data/forecasts.json", []), price); W("data/forecasts.json", ledger)
    out = dict(updated=now.strftime("%Y-%m-%d %H:%M UTC"), mode="recorded" if offline else "live", thesis=th, changes=ch, observations=obs, sources=status, headlines=news,
        ledger_summary={w: {s: sum(f["who_type"] == w and f["status"] == s for f in ledger) for s in ("open", "correct", "wrong")} for w in ("us", "analyst")})
    W("data/latest.json", out); W(f"data/snapshots/{now:%Y-%m-%d}.json", out)
    p = f"{R}/data/observations.csv"; new = not os.path.exists(p)
    seen = set() if new else {(r["metric"], r["as_of"], r["value"]) for r in csv.DictReader(open(p, encoding="utf-8"))}
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS, extrasaction="ignore")
        if new: w.writeheader()
        w.writerows(o for o in obs.values() if (o["metric"], o["as_of"], str(o["value"])) not in seen)
    if ch:
        log = J("data/alerts.json", []); log = [dict(date=now.strftime("%Y-%m-%d"), **c) for c in ch] + log; W("data/alerts.json", log[:1000])
    big = [c for c in ch if c["level"] == "high"]
    if big:                                                # a draft only when something changed
        lines = "\n".join("- " + c["text"] for c in big); L = th["levels"]
        open(f"{R}/drafts/{now:%Y-%m-%d}-change.md", "w", encoding="utf-8").write(f"# Draft for review. Not posted.\n\nWhat changed on {now:%d %B %Y}:\n{lines}\n\n**Current view:** {th['stance']}\n**Confidence:** {th['confidence']}. {th['confidence_basis']}\n\n**What would change it:** {th['scenarios']['base']['invalid'][0]}\n\nCheck each number in data/latest.json before posting.\n")
    ok = sum(str(v).startswith("ok") for v in status.values()); print(pl["headline"]); print(f"{th['stance']} | confidence {th['confidence']} | {ok}/{len(status)} sources live | {len(ch)} changes")
    for k, v in status.items():
        if not str(v).startswith("ok"): print("  ", k, v)
    s = os.environ.get("GITHUB_STEP_SUMMARY")
    if s: open(s, "a").write(f"## {pl['headline']}\n\nMarket view: {th['stance']}\n\nBitcoin ${th['price']:,.0f} on {th['as_of']}. {ok} of {len(status)} sources live.\n\n" + "\n".join(f"- {k}: {v}" for k, v in status.items()) + "\n")
    if not offline and str(status.get("btc", "")).startswith("failed"): sys.exit("No price source worked. Files were still written; see the list above.")
    if str(status["main_plan"]).startswith("failed"): sys.exit(f"The main plan {status['main_plan']}")
    if status.get("live_test", "ok") != "ok": sys.exit(f"The live test {status['live_test']}")
    return out

if __name__ == "__main__": main("--offline" in sys.argv)

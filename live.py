"""Hourly readings of the 17 indicators for the page. The plan itself still decides on the daily close.  python live.py path/to/compass"""
import csv, importlib.util, json, sys
import pandas as pd
from engine import plan

R = plan.ROOT
def readings(folder):
    """Runs the indicator bot's own formulas without touching its log. A source that fails keeps its last logged value."""
    sys.path.insert(0, folder); spec = importlib.util.spec_from_file_location("consensus_bot", f"{folder}/consensus_bot.py")
    bot = importlib.util.module_from_spec(spec); spec.loader.exec_module(bot)
    now = {r["key"]: r["raw"] for r in bot.evaluate() if r["raw"] is not None}
    last = list(csv.DictReader(open(f"{folder}/signal_history.csv", encoding="utf-8")))[-1]
    return now, last

def block(now, last, when):
    row = {**last, **now}; groups = plan.indicators(row); votes = [i["vote"] for g in groups for i in g["items"]]
    old = sorted(k for k in last if k in {x[0] for _, items in plan.GROUPS for x in items} and k not in now)
    return dict(updated=when.strftime("%Y-%m-%d %H:%M UTC"), buy_votes=votes.count("cheap"), sell_votes=votes.count("risky"), kept=old, indicators=groups)

def main(folder):
    now, last = readings(folder)
    if len(now) < 9: sys.exit(f"Only {len(now)} readings worked, so the page keeps the last ones.")
    p = f"{R}/data/plan.json"; q = json.load(open(p, encoding="utf-8")); q["live"] = block(now, last, pd.Timestamp.now(tz="UTC").tz_localize(None))
    with open(p, "w", encoding="utf-8") as f: json.dump(q, f, indent=1, ensure_ascii=False, default=lambda x: x.item())
    print(q["live"]["buy_votes"], "cheap,", q["live"]["sell_votes"], "expensive; kept from the log:", q["live"]["kept"])

if __name__ == "__main__": main(sys.argv[1])

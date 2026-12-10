"""Compare holdout configs across 08_holdout_v2.py output dirs (same cases, same judge).

Run from repo root:
  .venv/bin/python playground/12_holdout_compare.py <baseline.json> <config.json> [...]
Each path is a `<stem>.json` written by 08 (summary + runs with judge). Prints one row per config and a
case-stratified bootstrap 95% CI of the difference vs the first, for dq (mean of depth and findings,
the primary metric), depth, findings, steps, seconds and redundant charts.
"""

import importlib.util
import json
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).parent
_spec = importlib.util.spec_from_file_location("holdout_v2", HERE / "08_holdout_v2.py")
h = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(h)

KEYS = ("dq", "depth", "find", "insight", "steps", "secs", "redund")


def per_case(path: Path) -> dict:
    runs = json.loads(path.read_text())["runs"]
    cases: dict = {}
    for r in runs:
        j = r.get("judge", {})
        d, f = j.get("depth", 1), j.get("findings_quality", 3)
        cases.setdefault(r["id"], []).append({"pass": r["passed"], "steps": r["steps"], "secs": r["seconds"], "depth": d,
                                              "find": f, "dq": (d + f) / 2, "insight": j.get("insight", 0), "redund": j.get("redundant_charts", 0)})
    return cases


def main():
    paths = [Path(p) for p in sys.argv[1:]]
    data = {p: per_case(p) for p in paths}
    print(f"{'config':44} {'pass':>7} " + " ".join(f"{k:>7}" for k in KEYS))
    for p, cs in data.items():
        rows = [x for v in cs.values() for x in v]
        print(f"{p.parent.name[-15:] + '/' + p.stem:44} {sum(x['pass'] for x in rows):>3}/{len(rows):<3} "
              + " ".join(f"{st.mean(x[k] for x in rows):7.2f}" for k in KEYS))
    base = paths[0]
    for p in paths[1:]:
        print(f"\n{p.stem} vs {base.stem}:")
        for k in KEYS:
            d, lo, hi = h.boot_diff(data[base], data[p], k)
            flag = "  *" if lo > 0 or hi < 0 else ""
            print(f"  Δ{k:6} {d:+.2f}  95% CI [{lo:+.2f}, {hi:+.2f}]{flag}")


if __name__ == "__main__":
    main()

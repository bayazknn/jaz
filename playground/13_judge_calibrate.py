"""Calibrate the Claude-login judge (judge_cli) against the API judge on the same saved reports.

Run from repo root:  .venv/bin/python playground/13_judge_calibrate.py <runs.pkl> [...] [--n 30] [--effort low]
Each pkl needs a sibling <stem>.judge.json (API judge v2). Picks n reports spread over the files, re-judges
them with judge_cli, and prints per-metric mean difference, Pearson r and exact/within-1 agreement.
"""

import argparse
import json
import pickle
import random
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))
sys.path.insert(0, str(Path(__file__).parent))

import lab  # noqa: E402,F401  (.env for evalcore; judge_cli strips the API key for its own calls)
from judge_cli import judge_many_cli  # noqa: E402

METRICS = ("depth", "findings_quality", "relevance", "redundant_charts", "chart_fit")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pkls", nargs="+")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--effort")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    pool = []
    for p in map(Path, a.pkls):
        runs = pickle.loads(p.read_bytes())
        api = {(j["id"], j["rep"]): j for j in json.loads(p.with_suffix(".judge.json").read_text()) if "depth" in j}
        pool += [(r, api[(r["id"], r["rep"])]) for r in runs if (r["id"], r["rep"]) in api and r.get("report") is not None]
    random.Random(0).shuffle(pool)
    pick = pool[: a.n]
    cli = judge_many_cli([r for r, _ in pick], workers=a.workers, effort=a.effort)
    pairs = [(api, c) for (_, api), c in zip(pick, cli) if "depth" in c]
    print(f"judged {len(pairs)}/{len(pick)} with the CLI judge; mean secs {st.mean(c.get('_secs', 0) for _, c in pairs):.1f}")
    print(f"{'metric':18} {'api':>6} {'cli':>6} {'diff':>6} {'r':>6} {'exact':>6} {'±1':>6}")
    for m in METRICS:
        x, y = [a_[m] for a_, _ in pairs], [c[m] for _, c in pairs]
        r = st.correlation(x, y) if len(set(x)) > 1 and len(set(y)) > 1 else float("nan")
        print(f"{m:18} {st.mean(x):6.2f} {st.mean(y):6.2f} {st.mean(y) - st.mean(x):+6.2f} {r:6.2f} "
              f"{sum(i == j for i, j in zip(x, y)) / len(x):6.0%} {sum(abs(i - j) <= 1 for i, j in zip(x, y)) / len(x):6.0%}")
    out = Path(a.pkls[0]).parent / f"judge_calibration{'_' + a.effort if a.effort else ''}.json"
    out.write_text(json.dumps([{"id": c["id"], "rep": c["rep"], "api": {m: a_[m] for m in METRICS}, "cli": {m: c[m] for m in METRICS}}
                               for a_, c in pairs], indent=1))
    print("saved", out)


if __name__ == "__main__":
    main()

"""Holdout test for meta-loop v2: playbooks on the wide cases the meta-agent never saw (Qwen + depth judge).

Run from repo root:  .venv/bin/python playground/08_holdout_v2.py <playbook.json> [<playbook.json> ...] [--repeat 3]
Writes out/holdout_v2_<stamp>/<playbook stem>.json and prints a comparison with a case-stratified bootstrap CI
of the depth and steps difference against the first playbook.
"""

import argparse
import importlib.util
import json
import random
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location("improve_v2", HERE / "07_improve_v2.py")
imp = importlib.util.module_from_spec(spec)
sys.modules["improve_v2"] = imp
spec.loader.exec_module(imp)

from playbook import Playbook  # noqa: E402


def boot_diff(a: dict, b: dict, key: str, n: int = 4000) -> tuple[float, float, float]:
    """Mean(b) - mean(a) over cases, resampling cases then reps (case-stratified)."""
    cases = sorted(set(a) & set(b))
    rng = random.Random(0)
    diffs = []
    for _ in range(n):
        cs = [rng.choice(cases) for _ in cases]
        va = [rng.choice(a[c])[key] for c in cs for _ in a[c]]
        vb = [rng.choice(b[c])[key] for c in cs for _ in b[c]]
        diffs.append(st.mean(vb) - st.mean(va))
    diffs.sort()
    point = st.mean(x[key] for c in cases for x in b[c]) - st.mean(x[key] for c in cases for x in a[c])
    return point, diffs[int(0.025 * n)], diffs[int(0.975 * n)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("playbooks", nargs="+")
    ap.add_argument("--repeat", type=int, default=3)
    a = ap.parse_args()
    out = imp.OUT / f"holdout_v2_{datetime.now():%Y%m%d_%H%M%S}"
    out.mkdir(parents=True)
    per = {}
    for p in a.playbooks:
        pb = Playbook.load(Path(p))
        runs = imp.run_and_judge(pb.guidance(), pb.skill_dict(), imp.HOLDOUT, a.repeat, f"{out.name}/{Path(p).stem}")
        s = imp.summarize(runs)
        (out / f"{Path(p).stem}.json").write_text(json.dumps({"summary": s, "runs": imp.strip_for_meta(runs)}, default=str))
        cases = {}
        for r in runs:
            cases.setdefault(r["id"], []).append({"pass": r["passed"], "steps": r["steps"], "depth": r.get("judge", {}).get("depth", 1),
                                                  "redund": r.get("judge", {}).get("redundant_charts", 0)})
        per[p] = cases
        print(f"{Path(p).stem:30} {s['passed']}/{s['runs']} steps {s['mean_steps']} depth {s['mean_depth']} persp {s['mean_perspectives']} "
              f"redund {s['mean_redundant_charts']} relev {s['mean_relevance']} reads {s['skill_reads']}", flush=True)
    base = a.playbooks[0]
    for p in a.playbooks[1:]:
        for k in ("depth", "steps", "redund"):
            d, lo, hi = boot_diff(per[base], per[p], k)
            print(f"  {Path(p).stem} vs {Path(base).stem}: Δ{k} {d:+.2f}  95% CI [{lo:+.2f}, {hi:+.2f}]")
    print(f"results: {out}")


if __name__ == "__main__":
    main()

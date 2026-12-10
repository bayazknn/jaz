"""Holdout test for meta-loop v2: playbooks on the wide cases the meta-agent never saw (Qwen + depth judge).

Run from repo root:  .venv/bin/python playground/08_holdout_v2.py <playbook.json[@variant]> [...] [--repeat 3]
Each config also writes <stem>.pkl + .judge.json + a per-config HTML report (03's renderer), so
09_compare_html.py can build side-by-side review pages.
Writes out/holdout_v2_<stamp>/<playbook stem>.json and prints a comparison with a case-stratified bootstrap CI
of the depth and steps difference against the first playbook.
"""

import argparse
import importlib.util
import json
import pickle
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

_spec3 = importlib.util.spec_from_file_location("hard_eval", HERE / "03_hard_eval.py")
hard = importlib.util.module_from_spec(_spec3)
_spec3.loader.exec_module(hard)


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
    ap.add_argument("--model", default=None, help="analyst model (LiteLLM route); default Qwen")
    a = ap.parse_args()
    out = imp.OUT / f"holdout_v2_{datetime.now():%Y%m%d_%H%M%S}"
    out.mkdir(parents=True)
    per = {}
    for p in a.playbooks:
        path, _, variant = p.partition("@")
        variant = variant or "both"
        pb = Playbook.load(Path(path))
        tag = "" if not a.model else "~" + a.model.rsplit("/", 1)[-1]
        stem = f"{Path(path).stem}@{variant}{tag}"
        runs = imp.run_and_judge(pb.guidance(), pb.skill_dict(), imp.HOLDOUT, a.repeat, f"{out.name}/{stem}", variant=variant,
                                 **({"model": a.model} if a.model else {}))
        s = imp.summarize(runs)
        (out / f"{stem}.json").write_text(json.dumps({"summary": s, "runs": imp.strip_for_meta(runs)}, default=str))
        (out / f"{stem}.judge.json").write_text(json.dumps([{"id": r["id"], "rep": r["rep"], **r.get("judge", {})} for r in runs], indent=1))
        (out / f"{stem}.pkl").write_bytes(pickle.dumps([{k: v for k, v in r.items() if k != "judge"} for r in runs]))
        hard.render(runs, f"holdout {stem}", out / f"{stem}.html")
        cases = {}
        for r in runs:
            cases.setdefault(r["id"], []).append({"pass": r["passed"], "steps": r["steps"], "depth": r.get("judge", {}).get("depth", 1),
                                                  "redund": r.get("judge", {}).get("redundant_charts", 0),
                                                  "find": r.get("judge", {}).get("findings_quality", 3),
                                                  # primary metric: depth and findings together (less noise than either alone)
                                                  "dq": (r.get("judge", {}).get("depth", 1) + r.get("judge", {}).get("findings_quality", 3)) / 2})
        per[p] = cases
        print(f"{stem:30} {s['passed']}/{s['runs']} steps {s['mean_steps']} depth {s['mean_depth']} persp {s['mean_perspectives']} "
              f"redund {s['mean_redundant_charts']} relev {s['mean_relevance']} findings {s['mean_findings_quality']} insight {s.get('mean_insight')} "
              f"chart {s['mean_chart_fit']} reads {s['skill_reads']}", flush=True)
    base = a.playbooks[0]
    for p in a.playbooks[1:]:
        for k in ("dq", "depth", "find", "steps", "redund"):
            d, lo, hi = boot_diff(per[base], per[p], k)
            print(f"  {p} vs {base}: Δ{k} {d:+.2f}  95% CI [{lo:+.2f}, {hi:+.2f}]")
    print(f"results: {out}")


if __name__ == "__main__":
    main()

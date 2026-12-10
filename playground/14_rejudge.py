"""Re-judge saved holdout runs with the CURRENT default judge, into another results dir.

Run from repo root:
  .venv/bin/python playground/14_rejudge.py <08 dir>/<stem>.pkl [...] --out <dir> [--prefix qwen_]
Writes <out>/<prefix><stem>.{pkl,judge.json,json} in 08's formats, so 12_holdout_compare.py and
09_compare_html.py can compare them with runs judged by the same judge. The source files are untouched.
"""

import argparse
import importlib.util
import json
import pickle
import sys
from pathlib import Path

HERE = Path(__file__).parent
_spec = importlib.util.spec_from_file_location("improve_v2", HERE / "07_improve_v2.py")
v2 = importlib.util.module_from_spec(_spec)
sys.modules["improve_v2"] = v2
_spec.loader.exec_module(v2)

from judge import judge_many  # noqa: E402
from lab import SONNET  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pkls", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--prefix", default="")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for p in map(Path, a.pkls):
        runs = pickle.loads(p.read_bytes())
        js = {(j["id"], j["rep"]): j for j in judge_many(runs, SONNET)}
        for r in runs:
            j = js.get((r["id"], r["rep"]), {})
            r["judge"] = {k: v for k, v in j.items() if k not in ("id", "rep")}
        stem = a.prefix + p.stem
        (out / f"{stem}.judge.json").write_text(json.dumps([{"id": r["id"], "rep": r["rep"], **r["judge"]} for r in runs], indent=1))
        (out / f"{stem}.pkl").write_bytes(pickle.dumps([{k: v for k, v in r.items() if k != "judge"} for r in runs]))
        s = v2.summarize(runs)
        (out / f"{stem}.json").write_text(json.dumps({"summary": s, "runs": v2.strip_for_meta(runs)}, default=str))
        print(f"{stem}: judged {len(runs) - s['judge_errors']}/{len(runs)} with {next(iter(js.values())).get('_judge')}, "
              f"depth {s['mean_depth']}, findings {s['mean_findings_quality']}", flush=True)


if __name__ == "__main__":
    main()

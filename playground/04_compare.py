"""Compare hard-eval runs across variants (latest JSON per variant).

Run from repo root:  .venv/bin/python playground/04_compare.py [variant ...]
"""

import glob
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

OUT = Path(__file__).parent / "out"


def latest(variant: str) -> list[dict]:
    files = sorted(glob.glob(str(OUT / f"hard_qwen3.8-flash_{variant}_*.json")))
    return json.loads(Path(files[-1]).read_text()) if files else []


def main():
    variants = sys.argv[1:] or ["baseline", "strip", "noreject", "both"]
    print(f"{'variant':10} {'pass':>7} {'checks':>7} {'steps μ':>8} {'median':>6} {'max':>4} {'errs μ':>7} {'tok in μ':>9}  top errors")
    per_case = {}
    for v in variants:
        rs = latest(v)
        if not rs:
            print(f"{v:10} (no results)")
            continue
        ck = [c for r in rs for c in r["checks"]]
        steps = [r["steps"] for r in rs]
        errs = Counter(k for r in rs for k in r["error_kinds"])
        print(f"{v:10} {sum(r['passed'] for r in rs):>3}/{len(rs):<3} {sum(c['ok'] for c in ck):>3}/{len(ck):<3} "
              f"{statistics.mean(steps):>8.2f} {statistics.median(steps):>6} {max(steps):>4} "
              f"{statistics.mean(r['repl_errors'] for r in rs):>7.2f} {statistics.mean(r['prompt_tokens'] for r in rs):>9,.0f}  "
              f"{dict(errs.most_common(4))}")
        for r in rs:
            per_case.setdefault(r["id"], {}).setdefault(v, []).append(r["steps"])
        fails = [(r["id"], r["rep"], [c["name"] for c in r["checks"] if not c["ok"]] or r["error"]) for r in rs if not r["passed"]]
        for f in fails:
            print(f"{'':10}   ✗ {f}")
    print(f"\n{'case':28} " + " ".join(f"{v:>10}" for v in variants))
    for cid, d in per_case.items():
        print(f"{cid:28} " + " ".join(f"{'/'.join(map(str, d.get(v, []))):>10}" for v in variants))


if __name__ == "__main__":
    main()

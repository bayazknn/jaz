"""Pairwise judge vs the user's blind A/B picks.

Run from repo root:
  .venv/bin/python playground/17_pairwise_agreement.py playground/out/prefs/<prefs>.json [--reps 0 1 2] [--out <json>]
Judges the two configs named in the prefs file (judge_pair.py, both orders). Agreement is measured on
the prefs' rep; with --reps it also reports the pairwise win count over all given reps (a cheap A/B metric).
"""

import argparse
import json
import pickle
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))

from evalcore import ALL_CASES, OUT  # noqa: E402
from judge_pair import judge_pairs  # noqa: E402

CASES = {c.id: c for c in ALL_CASES}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prefs")
    ap.add_argument("--reps", nargs="+", type=int, default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    data = json.loads(Path(a.prefs).read_text())
    meta, prefs = data["meta"], data.get("prefs", {})  # prefs may be empty: then only the win counts
    (nx, px), (ny, py) = meta["pkls"].items()
    rx = {(r["id"], r["rep"]): r for r in pickle.loads(Path(px).read_bytes())}
    ry = {(r["id"], r["rep"]): r for r in pickle.loads(Path(py).read_bytes())}
    reps = a.reps or [meta["rep"]]
    keys = sorted(k for k in rx if k in ry and k[1] in reps)
    items = [(f"{cid}#{rep}", CASES[cid].question, rx[(cid, rep)]["report"], ry[(cid, rep)]["report"]) for cid, rep in keys]
    res = judge_pairs(items)
    name = {"x": nx, "y": ny, "tie": "tie"}
    agree = n = jt = 0
    print(f"pairwise judge vs user (rep {meta['rep']}):")
    for cid, p in prefs.items():
        if not p.get("pick"):
            continue
        user = "tie" if p["pick"] == "tie" else p[p["pick"]]
        r = res.get(f"{cid}#{meta['rep']}")
        if r is None:
            continue
        jw = name[r["winner"]]
        if user != "tie":
            n += 1
            jt += jw == "tie"
            agree += jw == user
        mark = "✓" if jw == user else ("·" if "tie" in (jw, user) else "✗")
        print(f"  {mark} {cid:38} user={user:12} judge={jw:12} orders={[name[o] for o in r['orders']]} {r['margins']}")
    print(f"agreement on decisive user picks: {agree}/{n} ({jt} judge ties)")
    wins = {nx: 0, ny: 0, "tie": 0}
    for r in res.values():
        wins[name[r["winner"]]] += 1
    print(f"pairwise wins over reps {reps}: {wins}")
    out = Path(a.out) if a.out else OUT / "prefs" / (Path(a.prefs).stem + ".pairwise.json")
    out.write_text(json.dumps(res, indent=1, default=str))
    print(out)


if __name__ == "__main__":
    main()

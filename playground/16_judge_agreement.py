"""How often does a judge agree with the user's blind A/B picks (from 15_pref_page.py)?

Run from repo root:
  .venv/bin/python playground/16_judge_agreement.py prefs.json --judged ins=<dir with ins judge.json> ins2=<dir> [--metric insight|dq]
For each judged version, the judge "prefers" the side with the higher metric on that case (rep of the page);
equal scores count as a judge tie. Agreement = picks where the judge prefers the same side (ties excluded
on the user side, reported separately).
"""

import argparse
import json
from pathlib import Path


def scores(judge_json: Path, rep: int, metric: str) -> dict:
    out = {}
    for j in json.loads(judge_json.read_text()):
        if j.get("rep") != rep or "depth" not in j:
            continue
        out[j["id"]] = (j["depth"] + j.get("findings_quality", 3)) / 2 if metric == "dq" else j.get(metric, 0)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prefs")
    ap.add_argument("--judged", nargs="+", required=True, help="label=dir; dir holds <stem>.judge.json for both pkls")
    ap.add_argument("--metric", default="insight")
    a = ap.parse_args()
    data = json.loads(Path(a.prefs).read_text())
    meta, prefs = data["meta"], data["prefs"]
    stems = {name: Path(p).stem for name, p in meta["pkls"].items()}
    picked = {c: p for c, p in prefs.items() if p.get("pick")}
    user_win = {}
    for c, p in picked.items():
        user_win[c] = "tie" if p["pick"] == "tie" else p[p["pick"]]
    names = list(stems)
    print(f"user picks: {len(picked)}; wins " + ", ".join(f"{n} {sum(v == n for v in user_win.values())}" for n in names)
          + f", tie {sum(v == 'tie' for v in user_win.values())}")
    for spec in a.judged:
        label, d = spec.split("=", 1)
        sc = {n: scores(Path(d) / f"{stems[n]}.judge.json", meta["rep"], a.metric) for n in names}
        agree = n_dec = jt = 0
        rows = []
        for c, w in user_win.items():
            x, y = sc[names[0]].get(c), sc[names[1]].get(c)
            if x is None or y is None:
                continue
            jw = "tie" if x == y else (names[0] if x > y else names[1])
            rows.append((c, w, jw, x, y))
            if w == "tie":
                continue
            n_dec += 1
            jt += jw == "tie"
            agree += jw == w
        print(f"\n[{label}] metric={a.metric}: judge agrees on {agree}/{n_dec} decisive user picks ({jt} judge ties)")
        for c, w, jw, x, y in rows:
            mark = "✓" if w == jw else ("·" if "tie" in (w, jw) else "✗")
            print(f"  {mark} {c:38} user={w:12} judge={jw:12} {names[0]}={x} {names[1]}={y}  {prefs[c].get('why', '')[:80]}")


if __name__ == "__main__":
    main()

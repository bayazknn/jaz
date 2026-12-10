"""Judge analytical depth of saved eval runs (Sonnet), and compare run sets.

Run from repo root:
  .venv/bin/python playground/06_judge.py judge <runs.pkl> [...]     # writes <runs>.judge.json
  .venv/bin/python playground/06_judge.py compare <runs.pkl> [...]   # pass/steps/tokens/depth table
"""

import json
import pickle
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))


from judge import judge_many  # noqa: E402
from lab import SONNET  # noqa: E402



def judge_file(path: Path, workers: int = 6) -> list[dict]:
    runs = pickle.loads(path.read_bytes())
    out = judge_many(runs, SONNET, workers)
    dst = path.with_suffix(".judge.json")
    dst.write_text(json.dumps(out, indent=1))
    ok = [j for j in out if "depth" in j]
    print(f"{path.name}: judged {len(ok)}/{len(out)}, depth μ {st.mean(j['depth'] for j in ok):.2f}", flush=True)
    return out


def compare(paths: list[Path]) -> None:
    print(f"{'runs':58} {'pass':>7} {'steps':>6} {'tok_in':>8} {'depth':>6} {'persp':>6} {'redund':>6} {'relev':>6} {'chart':>6} {'find':>6}")
    for p in paths:
        runs = pickle.loads(p.read_bytes())
        jf = p.with_suffix(".judge.json")
        js = [j for j in json.loads(jf.read_text()) if "depth" in j] if jf.exists() else []
        jm = (lambda k: f"{st.mean(j[k] if isinstance(j[k], (int, float)) else len(j[k]) for j in js):6.2f}") if js else (lambda k: "     -")
        print(f"{p.name[:58]:58} {sum(r['passed'] for r in runs):>3}/{len(runs):<3} {st.mean(r['steps'] for r in runs):6.2f} "
              f"{st.mean(r['prompt_tokens'] for r in runs):8,.0f} {jm('depth')} {jm('perspectives')} {jm('redundant_charts')} {jm('relevance')} {jm('chart_fit')} {jm('findings_quality') if js and 'findings_quality' in js[0] else '     -'}")


if __name__ == "__main__":
    cmd, files = sys.argv[1], [Path(f) for f in sys.argv[2:]]
    if cmd == "judge":
        for f in files:
            judge_file(f)
    compare(files)

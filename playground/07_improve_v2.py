"""Meta-loop v2: a Sonnet meta-agent evolves the playbook AND its skills library, on WIDE extracts
from TWO databases, optimizing analytical depth under a correctness constraint and a step budget.

Run from repo root:  .venv/bin/python playground/07_improve_v2.py [--seed playbooks/pb_v2_seed.json] [--max-evals 5] [--max-cost 8]

The meta-agent gets the baseline runs (traces, checks, steps, judge scores and missed opportunities) as
variables, edits a `Playbook` (workflow + tips in the prompt, skill cards read on demand), and tests
it with `evaluate()` on TRAIN cases only (Qwen solver + Sonnet depth judge). HOLDOUT cases stay unseen.
Writes out/improve_v2_<stamp>/ and analyze/playbooks/pb_v2_<stamp>.json (+ skills_<stamp>/).
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))

from evalcore import OUT, SUITES, run_case  # noqa: E402
from judge import judge_many  # noqa: E402
from lab import QWEN, SONNET, ConfigOverride, ReturnType, invoke, live  # noqa: E402
from jaz.hooks import RecursionLimit, TrajectoryDirectoryRecorder, ValidateReturn  # noqa: E402
from jaz.repl import PythonREPL  # noqa: E402
from analyst import FOLLOW_UP, TASK  # noqa: E402
from playbook import Playbook, SkillCard, write_skill_dir  # noqa: E402

PLAYBOOKS = Path(__file__).parent / "analyze" / "playbooks"
TRAIN = [f"{c}_wide" for c in (
    "genre_revenue_2012", "aov_by_country", "artist_revenue_trap", "pivot_genre_year",
    "wrong_sql_year", "unanswerable_margin", "messy_genre_revenue", "followup_add_chart",
    "nw_category_revenue_2017", "nw_freight_trap", "nw_pivot_country_year",
    "nw_wrong_sql_quarter", "nw_messy_shipping_delay", "nw_followup_add_chart")]
ALL_WIDE = [c.id for c in SUITES["chinook_wide"] + SUITES["northwind_wide"]]
HOLDOUT = [c for c in ALL_WIDE if c not in TRAIN]

DATASET_TERMS = re.compile(
    r"\b(chinook|northwind|invoice\w*|genre|artist|album|track|playlist|mediatype|"
    r"order details|shipvia|employeeterritor\w*|categoryname|productname|beverages|confections|"
    r"rock|metal|latin|usa|canada)\b", re.I)


def validate(pb: Playbook) -> None:
    g = pb.guidance()
    if len(g) > 4000:
        raise ValueError(f"workflow+tips render to {len(g)} chars; keep under 4000 (sent on every step). Move detail into skill cards")
    if len(pb.skills) > 12:
        raise ValueError(f"{len(pb.skills)} skill cards; keep at most 12")
    for name, c in pb.skills.items():
        if not isinstance(c, SkillCard):
            raise ValueError(f"skills[{name!r}] must be a SkillCard(when=..., body=...)")
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
            raise ValueError(f"skill name {name!r} must be kebab-case")
        if len(c.body) > 1500:
            raise ValueError(f"skill {name!r} body is {len(c.body)} chars; keep under 1500")
    text = g + "\n".join(f"{n} {c.when} {c.body}" for n, c in pb.skills.items())
    hits = sorted({m.group(0) for m in DATASET_TERMS.finditer(text)})
    if hits:
        raise ValueError(f"playbook names dataset-specific terms {hits}; make it general")


# ---------- shared evaluation ----------

def _trace(traj_dir: str) -> str:
    f = Path(traj_dir) / "trace.md"
    return f.read_text() if f.exists() else ""


def run_and_judge(guidance: str, skills: dict | None, case_ids: list[str], repeat: int, run_dir: str, workers: int = 28,
                  variant: str = "both", judge_model: str = SONNET, model: str = QWEN) -> list[dict]:
    jobs = [(cid, rep) for rep in range(repeat) for cid in case_ids]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        runs = list(pool.map(run_case, [c for c, _ in jobs], [model] * len(jobs), [r for _, r in jobs],
                             [run_dir] * len(jobs), [variant] * len(jobs), [guidance] * len(jobs), [skills] * len(jobs)))
    judged = {(j["id"], j["rep"]): j for j in judge_many(runs, judge_model, workers=6)}
    for r in runs:
        j = judged.get((r["id"], r["rep"]), {})
        r["judge"] = {k: v for k, v in j.items() if k not in ("id", "rep")}
    return runs


def summarize(runs: list[dict]) -> dict:
    js = [r["judge"] for r in runs if "depth" in r.get("judge", {})]
    per_case: dict[str, list] = {}
    for r in runs:
        per_case.setdefault(r["id"], []).append({"pass": r["passed"], "steps": r["steps"], "depth": r.get("judge", {}).get("depth")})
    return {
        "runs": len(runs), "passed": sum(r["passed"] for r in runs),
        "mean_steps": round(statistics.mean(r["steps"] for r in runs), 2),
        "mean_prompt_tokens": round(statistics.mean(r["prompt_tokens"] for r in runs)),
        "mean_depth": round(statistics.mean(j["depth"] for j in js), 2) if js else None,
        "mean_perspectives": round(statistics.mean(len(j["perspectives"]) for j in js), 2) if js else None,
        "mean_redundant_charts": round(statistics.mean(j["redundant_charts"] for j in js), 2) if js else None,
        "mean_relevance": round(statistics.mean(j["relevance"] for j in js), 2) if js else None,
        "mean_findings_quality": round(statistics.mean(j.get("findings_quality", 3) for j in js), 2) if js else None,
        "mean_insight": round(statistics.mean(j.get("insight", 0) for j in js), 2) if js else None,
        "mean_chart_fit": round(statistics.mean(j.get("chart_fit", 3) for j in js), 2) if js else None,
        "judge_errors": sum(1 for r in runs if "depth" not in r.get("judge", {})),
        "skill_reads": dict(Counter(n for r in runs for n in r.get("skills_read", []))),
        "per_case": per_case,
        "failed_checks": [(r["id"], r["rep"], [c["name"] for c in r["checks"] if not c["ok"]] or r["error"]) for r in runs if not r["passed"]],
    }


def strip_for_meta(runs: list[dict]) -> list[dict]:
    out = []
    for r in runs:
        r = {k: v for k, v in r.items() if k != "report"}
        r["trace"] = _trace(r.get("traj_dir", ""))
        out.append(r)
    return out


class _State:
    evals = 0
    max_evals = 5
    log_dir: Path = OUT


def evaluate(playbook: Playbook, case_ids: list[str] | None = None, repeat: int = 2) -> dict:
    """Run the Qwen analyst with `playbook` (guidance + skills library) on TRAIN cases, then judge
    every report's depth. Returns {"summary": {...}, "runs": [...]}: each run has its checks,
    steps, `skills_read`, full `trace`, and `judge` (depth, perspectives, redundant_charts,
    relevance, missed_opportunities). Slow (several minutes) and budgeted: see `evals_left()`."""
    if not isinstance(playbook, Playbook):
        raise TypeError(f"pass a Playbook, not {type(playbook).__name__}")
    validate(playbook)
    case_ids = case_ids or TRAIN
    bad = [c for c in case_ids if c not in TRAIN]
    if bad:
        raise ValueError(f"only train cases can be evaluated, not {bad}")
    if _State.evals >= _State.max_evals:
        raise RuntimeError("evaluation budget exhausted: return your best Playbook now")
    _State.evals += 1
    n = _State.evals
    runs = run_and_judge(playbook.guidance(), playbook.skill_dict(), case_ids, max(1, min(repeat, 3)),
                         f"{_State.log_dir.name}/eval{n}")
    summ = summarize(runs)
    playbook.save(_State.log_dir / f"eval{n}_playbook.json")
    (_State.log_dir / f"eval{n}.json").write_text(json.dumps(summ, indent=1))
    print(f"[evaluate #{n}] {summ['passed']}/{summ['runs']} passed, steps {summ['mean_steps']}, depth {summ['mean_depth']}, "
          f"redundant {summ['mean_redundant_charts']}, reads {summ['skill_reads']}", flush=True)
    return {"summary": summ, "runs": strip_for_meta(runs)}


def evals_left() -> int:
    """How many `evaluate` calls remain."""
    return _State.max_evals - _State.evals


META_TASK = """You improve an AI data analyst by evolving its playbook and its skills library.

The analyst (a small, fast model) is a JAZ agent that writes pandas code step by step in a Python REPL
and returns an `AnalysisReport` (answer table, extra tables, charts, summary, assumptions, warnings).
Its task text is `analyst_task`. A `Playbook` adds two things: `workflow` + `tips`, appended to its
task on every step, and `skills`, a library of named `SkillCard`s it can read on demand
(`skills.read(name)`), listed in a catalog by their `when` lines.

Its input is a user question, the rows a fetch step returned, and a semantic context. The fetch
step now selects WIDE extracts (every column of every joined table: dates, geography, product and
customer attributes, ...), so far more analysis is possible than the question's own columns allow.

Objective, in priority order:
1. Correctness is a hard constraint: never return a playbook whose evaluated pass count is below the baseline's.
2. **Analytical depth**: a reviewer (`judge`) scores each report's depth (1–5), lists its distinct
   perspectives, counts redundant charts (the same data in another chart type), and names missed
   opportunities. The user's complaint: charts repeat the same context in different chart types,
   instead of using the extra columns for genuinely different, relevant angles (trend, segment,
   mix, distribution, concentration, drivers, anomalies). Raise depth, cut redundancy, keep relevance.
3. Keep it fast: mean steps should stay at about 3.5 or below (baseline ~2.5), and the prompt part short.

You have:
- `current_playbook`: the starting point (its workflow/tips and 3 skill cards). Edit it or rebuild it.
- `baseline_runs` / `baseline_summary`: the current playbook on the train cases. Each run has checks,
  steps, `skills_read`, full `trace` and `judge`. Read them with code: what did the analyst
  analyze, which skills did it read, what did the judge say it missed?
- `evaluate(playbook, case_ids=None, repeat=2)`: runs and judges a candidate on the train cases
  (two databases, wide extracts). Slow and budgeted (`evals_left()`). Scores are noisy: compare means.
- `Playbook`, `SkillCard`: build your result with these.

Design guidance: keep the prompt part (workflow + tips) lean and put reusable data-science know-how
into skill cards with precise `when` lines (e.g. how to pick analysis angles from available columns,
time-series trends, segment comparison, concentration/Pareto, chart choice without redundancy, data
checks). Check in the traces that the analyst actually reads and applies the cards. Everything must be
general (any database): no table, column or value names from these datasets (the validator checks).
Put the measured numbers in `rationale`, and return the best playbook you measured."""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default=str(PLAYBOOKS / "pb_v2_seed.json"))
    ap.add_argument("--baseline", help="reuse a saved baseline runs JSON (from a previous run)")
    ap.add_argument("--max-evals", type=int, default=5)
    ap.add_argument("--max-cost", type=float, default=8.0)
    a = ap.parse_args()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    _State.max_evals = a.max_evals
    _State.log_dir = OUT / f"improve_v2_{stamp}"
    _State.log_dir.mkdir(parents=True, exist_ok=True)
    seed = Playbook.load(Path(a.seed))

    if a.baseline:
        base_runs = json.loads(Path(a.baseline).read_text())
    else:
        print("baseline: seed playbook on train cases (x2) ...", flush=True)
        runs = run_and_judge(seed.guidance(), seed.skill_dict(), TRAIN, 2, f"{_State.log_dir.name}/baseline")
        base_runs = strip_for_meta(runs)
        (_State.log_dir / "baseline_runs.json").write_text(json.dumps(base_runs))
    base = summarize(base_runs)
    (_State.log_dir / "baseline_summary.json").write_text(json.dumps(base, indent=1))
    print("baseline (train):", {k: base[k] for k in ("runs", "passed", "mean_steps", "mean_depth", "mean_redundant_charts", "skill_reads")}, flush=True)

    meta_repl = PythonREPL(
        allowed_imports=["json", "re", "statistics", "collections", "math", "itertools"],
        allow_timeout_pragma=False, exec_timeout=3000, reject_finish_on_printed_output=False,
    )
    with live(SONNET, max_cost=a.max_cost, max_calls=60, max_iterations=40), \
            ConfigOverride(repl=meta_repl), RecursionLimit(max_depth=2), \
            TrajectoryDirectoryRecorder(_State.log_dir / "meta_traj"):
        pb = invoke(
            ReturnType(Playbook),
            ValidateReturn(validate, max_failures=3),
            task=META_TASK,
            analyst_task=TASK + FOLLOW_UP,
            current_playbook=seed,
            baseline_runs=base_runs,
            baseline_summary=base,
            evaluate=evaluate,
            evals_left=evals_left,
            SkillCard=SkillCard,
        )

    dst = PLAYBOOKS / f"pb_v2_{stamp}.json"
    pb.save(dst)
    write_skill_dir(pb.skills, PLAYBOOKS / f"skills_v2_{stamp}")
    print("\n" + pb.guidance() + "\n\nSKILLS:\n" + "\n".join(f"- {k}: {v.when}" for k, v in pb.skills.items()))
    print("\nRationale:\n" + "\n".join(f"- {r}" for r in pb.rationale))
    print(f"\nplaybook: {dst}\nevals used: {_State.evals}\nholdout: {' '.join(HOLDOUT)}")


if __name__ == "__main__":
    main()

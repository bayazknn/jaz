"""Improvement loop: a Sonnet meta-agent (a JAZ invoke) learns a playbook for the Qwen analyze node.

Run from repo root:  .venv/bin/python playground/05_improve.py [--max-evals 5] [--max-cost 6]

Paper idea (AppWorld meta-agent): runs and their step records are *variables* the meta-agent reads
with code. It tests candidate guidance through an `evaluate` tool that runs the solver
(Qwen + analyze node) on TRAIN cases only, then returns a typed `Playbook`. HOLDOUT cases are never
shown to it; judge the playbook afterwards with:
  .venv/bin/python playground/03_hard_eval.py --guidance <playbook.md> --repeat 3 <holdout ids>
Writes out/improve_<stamp>/ (evals, meta trajectory) and analyze/playbooks/pb_<stamp>.md.
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))

from evalcore import OUT, run_case  # noqa: E402
from lab import QWEN, SONNET, ConfigOverride, ReturnType, invoke, live  # noqa: E402
from jaz.hooks import RecursionLimit, TrajectoryDirectoryRecorder, ValidateReturn  # noqa: E402
from jaz.repl import PythonREPL  # noqa: E402
from analyst import FOLLOW_UP, TASK  # noqa: E402
from suite import CASES  # noqa: E402

TRAIN = ["genre_revenue_2012", "aov_by_country", "artist_revenue_trap", "pivot_genre_year",
         "wrong_sql_year", "unanswerable_margin", "messy_genre_revenue", "followup_add_chart"]
HOLDOUT = [c.id for c in CASES if c.id not in TRAIN]

# Guidance must transfer to other databases: no names from this sample DB.
DATASET_TERMS = re.compile(r"\b(chinook|invoice\w*|genre|artist|album|track|playlist|mediatype|media type|"
                           r"rock|metal|latin|usa|canada|employee|support rep)\b", re.I)


@dataclass
class Playbook:
    """Guidance appended to the analyze agent's task. Must be general: it has to help on any
    database and question, so it must not name tables, columns, values or answers of a dataset.

    - `workflow`: how to plan the work in as few REPL steps as possible (what to do in each step).
    - `tips`: short, concrete rules that prevent observed mistakes or wasted steps.
    - `skills`: named data-science know-how cards (e.g. "pivot tables", "share of total",
      "validating a fetch result") the analyst should apply when relevant.
    - `rationale`: the evidence from runs behind each part (not shown to the analyst).
    """

    workflow: str
    tips: list[str] = field(default_factory=list)
    skills: dict[str, str] = field(default_factory=dict)
    rationale: list[str] = field(default_factory=list)

    def render(self) -> str:
        parts = [f"Workflow:\n{self.workflow.strip()}"]
        if self.tips:
            parts.append("Tips:\n" + "\n".join(f"- {t.strip()}" for t in self.tips))
        if self.skills:
            parts.append("Skills:\n" + "\n".join(f"- {k.strip()}: {v.strip()}" for k, v in self.skills.items()))
        return "\n\n".join(parts)


def validate_playbook(pb: Playbook) -> None:
    text = pb.render()
    if len(text) > 4000:
        raise ValueError(f"playbook renders to {len(text)} chars; keep it under 4000 (it is sent on every step)")
    hits = sorted({m.group(0) for m in DATASET_TERMS.finditer(text)})
    if hits:
        raise ValueError(f"playbook names dataset-specific terms {hits}; make it general")


# ---------- data for the meta-agent ----------

def _trace(traj_dir: Path) -> str:
    f = traj_dir / "trace.md"
    return f.read_text() if f.exists() else ""


def baseline_runs() -> list[dict]:
    """Latest large `both` run (the current default) for TRAIN cases, with each run's full trace."""
    path = max(glob.glob(str(OUT / "hard_qwen3.8-flash_both_*.json")), key=lambda f: len(json.loads(Path(f).read_text())))
    stamp = re.search(r"_both_(\d{8}_\d{6})\.json$", path).group(1)
    runs = []
    for r in json.loads(Path(path).read_text()):
        if r["id"] in TRAIN:
            r = {k: v for k, v in r.items() if k not in ("report",)}
            r["question"] = next(c.question for c in CASES if c.id == r["id"])
            r["trace"] = _trace(OUT / "traj" / f"hard_{stamp}_both" / f"{r['id']}_r{r['rep']}")
            runs.append(r)
    return runs


def summarize(runs: list[dict]) -> dict:
    steps = [r["steps"] for r in runs]
    per_case: dict[str, list[int]] = {}
    for r in runs:
        per_case.setdefault(r["id"], []).append(r["steps"])
    return {
        "runs": len(runs), "passed": sum(r["passed"] for r in runs),
        "mean_steps": round(statistics.mean(steps), 2), "median_steps": statistics.median(steps),
        "repl_errors_per_run": round(statistics.mean(r["repl_errors"] for r in runs), 2),
        "mean_prompt_tokens": round(statistics.mean(r["prompt_tokens"] for r in runs)),
        "steps_by_case": per_case,
        "failed_checks": [(r["id"], r["rep"], [c["name"] for c in r["checks"] if not c["ok"]] or r["error"])
                          for r in runs if not r["passed"]],
    }


# ---------- the evaluate tool ----------

class _State:
    evals = 0
    max_evals = 5
    log_dir: Path = OUT


def evaluate(guidance: str, case_ids: list[str] | None = None, repeat: int = 2) -> dict:
    """Run the Qwen analyze agent with `guidance` appended to its task, on TRAIN cases only.

    Returns {"summary": {...same keys as `baseline_summary`...}, "runs": [run records, each with
    its full step-by-step "trace" text]}. Defaults: all train cases, 2 repeats (steps are noisy:
    the same case can vary by several steps between repeats). Takes several minutes per call,
    and the number of calls is limited (see `evals_left()`).
    """
    if not isinstance(guidance, str):
        raise TypeError(f"guidance must be the rendered text (str), e.g. playbook.render(), not {type(guidance).__name__}")
    case_ids = case_ids or TRAIN
    bad = [c for c in case_ids if c not in TRAIN]
    if bad:
        raise ValueError(f"only train cases can be evaluated, not {bad}")
    if _State.evals >= _State.max_evals:
        raise RuntimeError("evaluation budget exhausted: return your best Playbook now")
    _State.evals += 1
    n = _State.evals
    jobs = [(cid, rep) for rep in range(max(1, min(repeat, 3))) for cid in case_ids]
    with ProcessPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(run_case, cid, QWEN, rep, f"{_State.log_dir.name}/eval{n}", "both", guidance) for cid, rep in jobs]
        runs = [f.result() for f in futs]
    for r in runs:
        r.pop("report", None)
        r["question"] = next(c.question for c in CASES if c.id == r["id"])
        r["trace"] = _trace(Path(r["traj_dir"]))
    result = {"summary": summarize(runs), "runs": runs}
    (_State.log_dir / f"eval{n}.json").write_text(json.dumps(
        {"guidance": guidance, "summary": result["summary"]}, indent=1))
    print(f"[evaluate #{n}] {result['summary']['passed']}/{result['summary']['runs']} passed, "
          f"mean steps {result['summary']['mean_steps']}", flush=True)
    return result


def evals_left() -> int:
    """How many `evaluate` calls remain."""
    return _State.max_evals - _State.evals


META_TASK = """You improve an AI data analyst by writing guidance for it.

The analyst (a small, fast model) is a JAZ agent: it writes pandas code step by step in a Python
REPL until it returns an `AnalysisReport` (answer table, extra tables, charts, summary,
assumptions, warnings). Its task text is `analyst_task`; learned guidance gets appended to it. Its
input is a user question, the raw SQL rows a fetch step produced, and a semantic context.

Goal: fewer REPL steps (LLM calls) per question, with **no loss of correctness**. Steps are the
speed metric. The analyst already passes nearly all checks, so correctness is a hard constraint and
steps are what to minimize. Errors are already rare (about 0.6 per run): most steps are the analyst's
own plan (inspect → compute → verify → charts → return), so the biggest lever is how it plans and
batches its work. Improving its prompt with tips, context and data-science skills is welcome.

You have:
- `baseline_runs`: the current analyst's runs on the train cases (several repeats each). Each run
  has its checks, steps, error kinds and its full step-by-step `trace` (the code it wrote in every
  step and what that code printed). Read the traces with code: find which steps were needed and
  which were wasted, and why.
- `baseline_summary`: the aggregate numbers to beat.
- `evaluate(guidance, case_ids=None, repeat=2)`: runs the analyst with your candidate guidance on
  the train cases and returns the same kind of summary and runs, traces included. It is slow and
  budgeted (`evals_left()`). Steps are noisy, so compare means over repeats, and don't overreact to one case.
- `Playbook`: what you return. It must be general (no table, column or value names from this
  dataset, as the validator checks) and short, because it is sent on every step.

Suggested method: study the baseline traces, form hypotheses, evaluate a candidate, read the new
traces to see whether the analyst actually followed it, refine, and return the best playbook you
measured. Never return guidance whose evaluated pass count is lower than the baseline's.
Put the measured numbers in `rationale`."""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-evals", type=int, default=5)
    ap.add_argument("--max-cost", type=float, default=6.0)
    a = ap.parse_args()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    _State.max_evals = a.max_evals
    _State.log_dir = OUT / f"improve_{stamp}"
    _State.log_dir.mkdir(parents=True, exist_ok=True)

    runs = baseline_runs()
    base = summarize(runs)
    print("baseline (train):", {k: base[k] for k in ("runs", "passed", "mean_steps", "median_steps", "repl_errors_per_run")})

    meta_repl = PythonREPL(
        allowed_imports=["json", "re", "statistics", "collections", "math", "itertools"],
        allow_timeout_pragma=False,
        exec_timeout=1800,  # an evaluate() call runs many solver runs
        reject_finish_on_printed_output=False,
    )
    with live(SONNET, max_cost=a.max_cost, max_calls=60, max_iterations=40), \
            ConfigOverride(repl=meta_repl), RecursionLimit(max_depth=2), \
            TrajectoryDirectoryRecorder(_State.log_dir / "meta_traj"):
        pb = invoke(
            ReturnType(Playbook),
            ValidateReturn(validate_playbook, max_failures=3),
            task=META_TASK,
            analyst_task=TASK + FOLLOW_UP,
            baseline_runs=runs,
            baseline_summary=base,
            evaluate=evaluate,
            evals_left=evals_left,
        )

    out = Path(__file__).parent / "analyze" / "playbooks"
    out.mkdir(exist_ok=True)
    md = out / f"pb_{stamp}.md"
    md.write_text(pb.render() + "\n")
    (_State.log_dir / "playbook.json").write_text(json.dumps(pb.__dict__, indent=1))
    print("\n" + pb.render() + "\n\nRationale:\n" + "\n".join(f"- {r}" for r in pb.rationale))
    print(f"\nplaybook: {md}\nevals used: {_State.evals}\nholdout: {' '.join(HOLDOUT)}")


if __name__ == "__main__":
    main()

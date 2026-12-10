"""Meta-loop v3: an OPUS meta-agent rewrites the Qwen analyst's playbook and skills for analytical DEPTH.

Run from repo root:  .venv/bin/python playground/10_improve_v3.py [--seed analyze/playbooks/pb_v2.2.json]
                         [--variant v23] [--run-budget 168] [--max-cost 25] [--baseline out/improve_v3_*/baseline_runs.json]

What changed vs v2 (07_improve_v2.py):
- meta model Opus (was Sonnet); solver Qwen flash with harness variant v23 (TASK_V3 + data profile +
  chart lint + theme + cleaning guard); judge v2 (Sonnet, anchored rubric, evidence first, findings_quality).
- the meta brief is a full design brief: who reads the playbook (a small fast model) and how to write
  for it, what the judge rewards and why, how noisy the measurements are, and a budget in RUNS
  (a cheap subset smoke test no longer costs a whole evaluation).
- skill cards may carry code templates (body <= 2500 chars, <= 14 cards); prompt part still <= 4000 chars.
Writes out/improve_v3_<stamp>/ and analyze/playbooks/pb_v3_<stamp>.json (+ skills_v3_<stamp>/).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
_spec = importlib.util.spec_from_file_location("improve_v2", HERE / "07_improve_v2.py")
v2 = importlib.util.module_from_spec(_spec)
sys.modules["improve_v2"] = v2
_spec.loader.exec_module(v2)

from evalcore import OUT  # noqa: E402
from lab import OPUS, ConfigOverride, ReturnType, invoke, live  # noqa: E402
from jaz.hooks import RecursionLimit, TrajectoryDirectoryRecorder, ValidateReturn  # noqa: E402
from jaz.repl import PythonREPL  # noqa: E402
from analyst import FOLLOW_UP, FOLLOW_UP_KEEP, TASK_V3  # noqa: E402
from judge import TASK as JUDGE_TASK, Judgement  # noqa: E402
from playbook import Playbook, SkillCard, write_skill_dir  # noqa: E402

PLAYBOOKS = HERE / "analyze" / "playbooks"
TRAIN, HOLDOUT, DATASET_TERMS = v2.TRAIN, v2.HOLDOUT, v2.DATASET_TERMS
MAX_GUIDANCE, MAX_CARDS, MAX_CARD_BODY = 4000, 14, 2500


def validate(pb: Playbook) -> None:
    g = pb.guidance()
    if len(g) > MAX_GUIDANCE:
        raise ValueError(f"workflow+tips render to {len(g)} chars; the limit is {MAX_GUIDANCE} because the analyst "
                         "re-reads them on every step. Move detail into skill cards")
    if len(pb.skills) > MAX_CARDS:
        raise ValueError(f"{len(pb.skills)} skill cards; the limit is {MAX_CARDS}")
    for name, c in pb.skills.items():
        if not isinstance(c, SkillCard):
            raise ValueError(f"skills[{name!r}] must be a SkillCard(when=..., body=...)")
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
            raise ValueError(f"skill name {name!r} must be kebab-case")
        if len(c.body) > MAX_CARD_BODY:
            raise ValueError(f"skill {name!r} body is {len(c.body)} chars; the limit is {MAX_CARD_BODY}")
    text = g + "\n".join(f"{n} {c.when} {c.body}" for n, c in pb.skills.items())
    hits = sorted({m.group(0) for m in DATASET_TERMS.finditer(text)})
    if hits:
        raise ValueError(f"playbook names dataset-specific terms {hits}; it must work on any database, so make it general")


class _State:
    runs_used = 0
    run_budget = 168
    evals = 0
    variant = "v23"
    log_dir: Path = OUT


def evaluate(playbook: Playbook, case_ids: list[str] | None = None, repeat: int = 2) -> dict:
    """Run the Qwen analyst with `playbook` on train cases, judge each report, and return
    {"summary": {...}, "runs": [...]}. Costs len(case_ids) * repeat runs from the budget
    (`runs_left()`); a full evaluation (14 cases x 2) is 28 runs and takes about 10 minutes.
    Each run: id, passed, checks, steps, repl_errors, error_kinds, skills_read, prompt_tokens,
    `trace` (the analyst's full trajectory as markdown) and `judge` (evidence, depth,
    findings_quality, perspectives, redundant_charts, relevance, missed_opportunities, chart_fit)."""
    if not isinstance(playbook, Playbook):
        raise TypeError(f"pass a Playbook, not {type(playbook).__name__}")
    validate(playbook)
    case_ids = list(case_ids or TRAIN)
    bad = [c for c in case_ids if c not in TRAIN]
    if bad:
        raise ValueError(f"only train cases can be evaluated, not {bad}")
    repeat = max(1, min(repeat, 3))
    cost = len(case_ids) * repeat
    if _State.runs_used + cost > _State.run_budget:
        raise RuntimeError(f"this evaluation needs {cost} runs but only {runs_left()} are left: "
                           "evaluate fewer cases, or return your best measured Playbook now")
    _State.runs_used += cost
    _State.evals += 1
    n = _State.evals
    runs = v2.run_and_judge(playbook.guidance(), playbook.skill_dict(), case_ids, repeat,
                            f"{_State.log_dir.name}/eval{n}", variant=_State.variant)
    summ = v2.summarize(runs)
    playbook.save(_State.log_dir / f"eval{n}_playbook.json")
    (_State.log_dir / f"eval{n}.json").write_text(json.dumps(summ, indent=1))
    print(f"[evaluate #{n}] {len(case_ids)}x{repeat}: {summ['passed']}/{summ['runs']} passed, steps {summ['mean_steps']}, "
          f"depth {summ['mean_depth']}, findings {summ['mean_findings_quality']}, redundant {summ['mean_redundant_charts']}, "
          f"chart {summ['mean_chart_fit']}, reads {summ['skill_reads']} | runs left {runs_left()}", flush=True)
    return {"summary": summ, "runs": v2.strip_for_meta(runs)}


def runs_left() -> int:
    """Analyst runs left in the evaluation budget."""
    return _State.run_budget - _State.runs_used


META_TASK = """<context>
You are improving the analysis agent of an enterprise text-to-SQL analytics product. A user asks a
business question; a fetch step writes SQL (joins, filters, no aggregation) and returns raw rows; the
analysis agent then writes pandas code in a Python REPL, step by step, and returns an `AnalysisReport`:
an answer table, extra tables, up to 3 charts, a summary, assumptions and warnings. The fetch step
selects wide extracts (every column of every joined table), so the rows carry dates, geography,
customer and product attributes, prices and quantities well beyond what the question names.

The product is correct and fast today. Its weakness is depth. Reports answer the question and then
add views of the same numbers (a share column, a top-N cut, the same grouping as another chart)
instead of explaining the answer: what drives it, how it changed, where it differs by segment. A
business user reading the report should learn why the answer is what it is, not only what it is.
Your job is to change the analyst's context (its playbook and skills library) so that its reports
explain, while staying correct and fast.
</context>

<the_analyst>
The analyst is a small, fast model (Qwen 3.8 Flash). You are writing for it, so write the way that
works for it:
- It acts on concrete, imperative instructions and copies patterns literally. "Be insightful" changes
  nothing; "for each of the top 3 groups, compute units, orders and average price, and say which one
  explains the gap to the next group" changes behavior. A short code template it can adapt is worth
  more than a paragraph of principle, provided the template is correct for any schema.
- It plans poorly but follows recipes well. Give it decision rules keyed to what the data has
  ("if the profile lists a date column with 3 or more periods, ...") rather than open choices.
- It re-reads the whole prompt on every step, and every extra REPL step costs latency. Keep the
  always-on part short and move detail into skill cards.
- Skill cards only help when it reads them, and it reads a card when the catalog line (`when`)
  plainly matches its situation and the workflow tells it to read cards in its first cell. Check in
  the traces (`skills_read`, and the code that follows) whether a card was read AND applied.
- Its typical failures cost steps: guessed column names (KeyError), mixing int and str years, charts
  built from the wrong frame, splitting imports and prints into extra cells. Any recipe you add must
  not invite these.

Its prompt, in order: `analyst_task` (fixed base task; you cannot change it), then a data profile the
system computes (row count, row key, duplicate copies, Dates / Dimensions / Measures / Ids with ranges
and top values), then your playbook's workflow and tips, then for follow-ups `follow_up_task`. The
skills catalog (card names and `when` lines) is the docstring of its `skills` variable. Charts: the
analyst chooses the form; the system strips its styling and applies one theme, and a lint rejects
dual axes, pies with more than 6 slices, more than 8 colors and one-bar charts. Read a full trace in
`baseline_runs` early on to see exactly what the analyst sees and does.
</the_analyst>

<objective>
Maximize analytical depth subject to two constraints.
1. Correctness (hard constraint): the evaluated pass count must not fall below the baseline's.
   A depth gain that costs a correctness failure is a loss.
2. Speed (soft constraint): mean steps at or below about 3.2 (baseline is about 2.5). Each step is
   a full model call on a long prompt.
3. Depth (the objective), as scored by the reviewer in `judge_rubric`: mainly `depth` and
   `findings_quality`, while `redundant_charts` stays low and `relevance` does not drop. The judge
   is calibrated against padding: more tables of the same grouping score lower, not higher. The
   reliable route to a 4 is at least one angle that explains the answer with numbers (a driver
   decomposition such as volume x price or count x average, a contrast between segments or periods,
   or a concentration finding), stated as a finding in the summary.

Your final playbook will also be tested on 14 holdout cases you never see (other questions, both
databases), so prefer general analytical habits over fixes for particular train cases.
</objective>

<resources>
Variables in your REPL:
- `current_playbook`: the starting `Playbook` (workflow, tips, 6 skill cards). Edit it or rebuild it.
- `baseline_runs`, `baseline_summary`: the current playbook on all train cases (14 cases x 2). Each
  run has id, passed, checks, steps, skills_read, `trace` (markdown of the whole trajectory, including
  the analyst's prompt and every code cell) and `judge` (evidence, depth, findings_quality,
  perspectives, redundant_charts, relevance, missed_opportunities, chart_fit).
- `judge_rubric`: the reviewer's instructions and scoring schema, verbatim.
- `analyst_task`, `follow_up_task`: the analyst's fixed task text.
- `train_cases`: the train case ids.
- `evaluate(playbook, case_ids=None, repeat=2)`: runs and judges a candidate on train cases and returns
  the same structure as the baseline. It costs len(case_ids) * repeat runs; `runs_left()` tells you
  what remains. A full evaluation is 28 runs and about 10 minutes.
- `Playbook(workflow=str, tips=list[str], skills=dict[str, SkillCard], rationale=list[str])` and
  `SkillCard(when=str, body=str)`.
</resources>

<measurement>
The scores are noisy. One run's depth varies by about plus or minus 0.7 on the same case, so a mean
over 28 runs has a standard error of about 0.12. Treat a difference below about 0.2 as noise unless it
repeats. Compare candidates on the same cases and repeats. A subset evaluation (say 6 cases x 1) is
a cheap way to catch crashes, step blow-ups and unread cards before you spend a full evaluation; do
not use it to rank candidates. Keep enough budget for a final full evaluation of the candidate you
return.
</measurement>

<how_to_work>
A sequence that works well:
1. Diagnose with code before changing anything. Aggregate the judge's evidence and
   missed_opportunities across the baseline, find the cases with the lowest depth and findings
   scores, and read two or three of those traces end to end. Note what the analyst actually computed,
   which cards it read, what it ignored in the data profile, and how its summary is phrased.
2. Write down the two or three causes you believe hold depth back, each with the evidence for it.
3. Make a targeted change for each cause. Typical levers: a workflow step that forces the
   explanation (pick the driver angle from the profile and compute it in the build cell); a skill
   card with a compact, schema-agnostic code template for a driver decomposition or a period or
   segment contrast; a summary formula that the analyst fills in (finding, number, comparison,
   reason); sharper `when` lines so the right card is read; removing guidance that is redundant or
   that the traces show is ignored.
4. Smoke test on a few cases, fix what breaks, then run a full evaluation. Repeat with what you learned.
5. Return the best playbook you measured on a full evaluation, not your latest idea.
</how_to_work>

<playbook_rules>
- The validator enforces: workflow plus tips render to at most 4000 characters; at most 14 skill
  cards; each card body at most 2500 characters; kebab-case card names; no table, column or value
  names from the train databases (the product runs on any schema).
- Code templates in cards must use placeholders taken from the data profile's roles (a measure, a
  dimension, a date, an order id), not names from these datasets, and must be correct pandas.
- Keep what the baseline already does well: the 3-step rhythm, follow-up handling (build on
  `previous`), the no-proxy rule for unanswerable questions, de-duplication only on a row key,
  and chart form choice. Change it only with evidence.
- `rationale`: one line per evaluation you ran (what changed, the measured pass count, steps, depth,
  findings_quality, redundant charts), then one line on why the returned playbook is the best.
</playbook_rules>

Return the `Playbook`."""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default=str(PLAYBOOKS / "pb_default.json"))
    ap.add_argument("--variant", default="v23")
    ap.add_argument("--baseline", help="reuse a saved baseline_runs.json")
    ap.add_argument("--run-budget", type=int, default=168)
    ap.add_argument("--max-cost", type=float, default=25.0)
    a = ap.parse_args()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    _State.run_budget, _State.variant = a.run_budget, a.variant
    _State.log_dir = OUT / f"improve_v3_{stamp}"
    _State.log_dir.mkdir(parents=True, exist_ok=True)
    seed = Playbook.load(Path(a.seed))
    validate(seed)

    if a.baseline:
        base_runs = json.loads(Path(a.baseline).read_text())
    else:
        print(f"baseline: seed playbook, variant {a.variant}, train cases x2 ...", flush=True)
        runs = v2.run_and_judge(seed.guidance(), seed.skill_dict(), TRAIN, 2, f"{_State.log_dir.name}/baseline", variant=a.variant)
        base_runs = v2.strip_for_meta(runs)
        (_State.log_dir / "baseline_runs.json").write_text(json.dumps(base_runs, default=str))
    base = v2.summarize(base_runs)
    (_State.log_dir / "baseline_summary.json").write_text(json.dumps(base, indent=1))
    print("baseline (train):", {k: base[k] for k in ("runs", "passed", "mean_steps", "mean_depth", "mean_findings_quality",
                                                     "mean_redundant_charts", "mean_chart_fit", "skill_reads")}, flush=True)
    print("top missed:", Counter(m for r in base_runs for m in r.get("judge", {}).get("missed_opportunities", [])).most_common(5), flush=True)

    judge_rubric = JUDGE_TASK + "\n\nScoring schema (`Judgement`):\n" + (Judgement.__doc__ or "")
    meta_repl = PythonREPL(
        allowed_imports=["json", "re", "statistics", "collections", "math", "itertools", "textwrap"],
        allow_timeout_pragma=False, exec_timeout=3600, reject_finish_on_printed_output=False,
    )
    with live(OPUS, max_cost=a.max_cost, max_calls=70, max_iterations=45), \
            ConfigOverride(repl=meta_repl), RecursionLimit(max_depth=2), \
            TrajectoryDirectoryRecorder(_State.log_dir / "meta_traj"):
        pb = invoke(
            ReturnType(Playbook),
            ValidateReturn(validate, max_failures=3),
            task=META_TASK,
            analyst_task=TASK_V3,
            follow_up_task=FOLLOW_UP + FOLLOW_UP_KEEP,
            judge_rubric=judge_rubric,
            current_playbook=seed,
            baseline_runs=base_runs,
            baseline_summary=base,
            train_cases=list(TRAIN),
            evaluate=evaluate,
            runs_left=runs_left,
            Playbook=Playbook,
            SkillCard=SkillCard,
        )

    dst = PLAYBOOKS / f"pb_v3_{stamp}.json"
    pb.save(dst)
    write_skill_dir(pb.skills, PLAYBOOKS / f"skills_v3_{stamp}")
    print("\n" + pb.guidance() + "\n\nSKILLS:\n" + "\n".join(f"- {k}: {v.when}" for k, v in pb.skills.items()))
    print("\nRationale:\n" + "\n".join(f"- {r}" for r in pb.rationale))
    print(f"\nplaybook: {dst}\nevaluations: {_State.evals}, runs used: {_State.runs_used}/{_State.run_budget}")


if __name__ == "__main__":
    main()

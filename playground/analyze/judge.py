"""LLM judge for analytical depth (Sonnet). Correctness is checked elsewhere; this scores how deep
and varied the analysis is, given the columns that were available to the analyst.

`judge_run(run, columns)` returns a dict; run it in worker processes (JAZ exec timeout needs a main thread).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

import pandas as pd

from jaz import ConfigOverride, invoke
from jaz.hooks import ReturnType
from jaz.repl import PythonREPL


JUDGE_VERSION = "ins2"  # ins2 (2026-12-11): tables weigh most for insight (user feedback); ins = first insight score  # bump when the rubric changes; tags every judgement (compare only equal tags)


@dataclass
class Judgement:
    """Your assessment of one analysis report. Fill `evidence` first; the scores must follow from it.

    - `evidence`: 3-6 short lines, one per observation, citing the report: which angles it covers,
      which of them explain the answer (and how), what is repeated, what the columns allowed but
      the report ignored. Quote numbers or titles from the report where it helps.
    - `perspectives`: the distinct analytical angles across answer, extra tables and charts, one short
      phrase each ("revenue by category", "monthly trend of the top 3", "price vs volume per segment").
      A re-sort, a top-N cut, a share column or another chart type of the same grouping is NOT a new angle.
    - `depth` (1-5), anchored:
        1 = restates the answer only.
        2 = the answer plus re-cuts of the same grouping (shares, top-N, another chart type).
        3 = one or two genuinely new angles, described rather than explained ("sales rose in 2012").
        4 = several relevant angles, and at least one EXPLAINS the answer: a driver decomposition
            (volume x price, count x average), a contrast between segments or periods, or a concentration
            finding, each quantified.
        5 = senior-analyst work: angles chosen for this question from the most informative columns,
            the summary tells a coherent story of what drives the answer and what changed, every claim
            carries a number, nothing is redundant. Rare.
    - `findings_quality` (1-5): the summary as findings. 1 = describes the tables/charts ("the chart
      shows ..."); 3 = states facts with numbers; 5 = facts with numbers plus comparisons and reasons
      that a decision maker can act on.
    - `redundant_charts`: how many charts repeat a perspective already shown by another chart or table.
    - `relevance` (1-5): how well the extra analysis serves the user's question (5 = every addition
      helps answer or explain it; 1 = padding unrelated to it).
    - `missed_opportunities`: up to 3 of the most valuable angles the available columns allowed but
      the report did not use, each as a concrete instruction ("revenue by billing country for the top genre").
    - `insight` (1-5): what a business user LEARNS that they could not see in the answer table alone.
      Count only findings stated in the summary or in table/chart titles AND backed by a table or chart.
      The extra TABLES are the main evidence: read each table's TITLE (does it state a conclusion with a
      number?) and its COLUMNS (does it put the deciding quantities side by side: count, value per event,
      ratio, share of a change, rank by two measures, a test result?). A table that answers its own
      question this way is worth more than a chart; charts usually repeat tables, so weigh them little.
        1 = nothing beyond the answer.
        2 = obvious facts: the leader leads, totals, shares, "X is highest".
        3 = one non-obvious finding with a number (a reversal, a gap, a concentration).
        4 = several non-obvious findings, and at least one table TESTS competing explanations
            (volume vs value per unit, breadth vs intensity, rank by one measure vs rank by another,
            growth from new vs existing members) and says which one wins, with numbers.
        5 = surprising findings that would change a decision (a rank flip, a hidden concentration, a trend
            the total hides, a data issue that inflates the answer), each evidenced, titles stating the
            conclusion. Rare.
    - `chart_fit` (1-5): do the chart forms fit their jobs (ranking -> sorted bars, trend -> line over
      ordered time, pivot -> heatmap or a few lines, relationship -> scatter; no pie of many slices, no
      dual axis, at most ~8 colors, titles state the takeaway)? 3 if there are no charts.
    """

    evidence: list[str]
    depth: int
    perspectives: list[str]
    redundant_charts: int
    relevance: int
    findings_quality: int = 3
    missed_opportunities: list[str] = field(default_factory=list)
    chart_fit: int = 3
    insight: int = 2


def _table(t: pd.DataFrame, n: int) -> str:
    return f"columns={list(map(str, t.columns))}\n{t.head(n).to_string(max_colwidth=40)}"


def digest(report) -> str:
    parts = [f"ANSWER TABLE ({len(report.answer_table)} rows): {_table(report.answer_table, 5)}"]
    for title, t in report.extra_tables.items():
        parts.append(f"EXTRA TABLE '{title}' ({len(t)} rows): {_table(t, 5)}")
    for c in report.charts:
        spec = c.vega_lite
        layers = spec.get("layer") or [spec]
        marks = [(lyr.get("mark") or {}).get("type") if isinstance(lyr.get("mark"), dict) else lyr.get("mark") for lyr in layers]
        enc = {k: v.get("field") for lyr in layers for k, v in (lyr.get("encoding") or {}).items() if isinstance(v, dict) and v.get("field")}
        vals = (spec.get("data") or {}).get("values") or (layers[0].get("data") or {}).get("values") or []
        types = {k: v.get("type") for lyr in layers for k, v in (lyr.get("encoding") or {}).items() if isinstance(v, dict) and v.get("type")}
        parts.append(f"CHART '{c.title}': marks={marks} encoding={enc} types={types} points={len(vals)}")
    status = getattr(report, "answer_status", "answered")
    if status != "answered":
        parts.insert(0, f"STATUS: {status} | NEXT STEP: {getattr(report, 'next_step', '')}")
    parts.append(f"SUMMARY: {report.summary}")
    if report.warnings:
        parts.append("WARNINGS: " + " | ".join(report.warnings))
    return "\n\n".join(parts)


TASK = """You are a senior analytics lead reviewing an analyst's report before it reaches a business user.
Your scores train an automatic prompt optimizer, so they must reward real insight and nothing else:
an optimizer will happily learn to pad reports if padding scores well.

Inputs:
- `question`: what the user asked.
- `available_columns`: every column the analyst had. Use it to judge what was possible.
- `report`: a digest of the report (answer table, extra tables with their first rows, chart specs
  as mark/encoding/point counts, summary, warnings).

Correctness is checked by other tests: do not re-check numbers, and do not reward or punish the answer itself.

How to judge:
1. List the angles the report covers, then merge the ones that are the same grouping re-cut.
2. Ask of each remaining angle: does it explain the answer (why, what changed, where it differs), or only add a view?
3. Compare with `available_columns`: which informative columns (dates, geography, segments, prices,
   quantities) were ignored although they would explain the answer?
4. Ask what the user learns that is NOT visible in the answer table: which findings are non-obvious,
   and does any table test two possible explanations against each other? Judge this mainly from the
   extra tables' titles (stated conclusions) and columns (comparisons side by side), not from the charts.
5. Write `evidence`, then the scores.

Calibration:
- More tables or charts is not more depth. Six re-cuts of one grouping are a 2; two angles that explain the answer beat them.
- A short report can score 4 when its angles explain the answer with numbers.
- Generic sentences ("revenue varies across segments") earn nothing; numbers and comparisons do.
- When the data cannot answer the question, judge whether the report says so clearly and still gives
  useful, clearly labeled context; do not punish it for a missing answer.
- Use the full 1-5 range; a 5 should be rare.

Return a `Judgement` right away. You need no code beyond constructing it."""


def judge_run(run: dict, columns: list[str], model: str) -> dict:
    """Judge one eval run (needs run['report']); returns the Judgement as a dict plus ids."""
    from lab import live  # imported here so worker processes load .env

    rep = run["report"]
    if rep is None:
        return {"id": run["id"], "rep": run["rep"], "error": "no report"}
    with live(model, max_cost=0.15, max_calls=4, max_iterations=4, trace=False), \
            ConfigOverride(repl=PythonREPL(allowed_imports=[], reject_finish_on_printed_output=False)):
        j = invoke(ReturnType(Judgement), task=TASK, question=run.get("question", ""),
                   available_columns=columns, report=digest(rep))
    return {"id": run["id"], "rep": run["rep"], **asdict(j)}


if __name__ == "__main__":  # smoke: print one digest
    import pickle
    import sys
    rs = pickle.load(open(sys.argv[1], "rb"))
    print(digest(rs[0]["report"]))
    print(json.dumps({k: v for k, v in rs[0].items() if k in ("id", "rep", "steps")}))


def columns_of(case) -> list[str]:
    from evalcore import query
    return list(query(f"SELECT * FROM ({case.sql}) LIMIT 0", case.dataset).columns)


def _job(run, columns, model):
    try:
        return judge_run(run, columns, model)
    except Exception as e:  # one failed judgement must not sink the batch
        return {"id": run["id"], "rep": run["rep"], "error": f"{type(e).__name__}: {e}"[:300]}


def judge_many(runs: list[dict], model: str, workers: int = 6, backend: str | None = None) -> list[dict]:
    """Judge runs (each needs 'id', 'rep', 'report'); adds 'question' if missing.

    backend "cli" (default since 2026-12-10): headless Claude Code on the user's Claude login (judge_cli.py),
    no API credit. backend "api": LiteLLM + ANTHROPIC_API_KEY in worker processes (the judge used for every
    score before that date). Override with JAZ_JUDGE=api. The two judges are NOT interchangeable: the CLI
    judge scores ~+0.3 higher on depth/findings (13_judge_calibrate.py), so never compare across them.
    """
    import os
    backend = backend or os.getenv("JAZ_JUDGE", "cli")
    if backend == "cli":
        from judge_cli import judge_many_cli
        return judge_many_cli(runs, model="sonnet" if "sonnet" in model else model.rsplit("/", 1)[-1], workers=workers)
    from concurrent.futures import ProcessPoolExecutor
    from evalcore import ALL_CASES
    cases = {c.id: c for c in ALL_CASES}
    for r in runs:
        r.setdefault("question", cases[r["id"]].question)
    cols = {cid: columns_of(cases[cid]) for cid in {r["id"] for r in runs}}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        out = list(pool.map(_job, runs, [cols[r["id"]] for r in runs], [model] * len(runs)))
    return [{**j, "_judge": f"api:{model}"} if "depth" in j else j for j in out]

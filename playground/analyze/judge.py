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


@dataclass
class Judgement:
    """Assessment of one analysis report.

    - `depth` (1–5): 1 = only restates the answer; 2 = the answer plus trivial variations (the same
      breakdown again, other chart types, or a mere re-sort); 3 = one or two genuinely new, relevant angles;
      4 = several relevant angles (e.g. trend over time, segment comparison, distribution or
      concentration, drivers) with quantified insights; 5 = what a senior analyst would deliver: a
      well-chosen set of angles that uses the most informative available columns, insights stated
      with numbers, and no redundancy.
    - `perspectives`: the distinct analytical angles across the answer, extra tables and charts, one
      short phrase each (e.g. "revenue by category", "monthly trend", "top-5 concentration").
      The same data shown in another chart type is NOT a new perspective.
    - `redundant_charts`: how many charts repeat a perspective already shown by another chart or table.
    - `relevance` (1–5): how well the extra analysis serves the user's question.
    - `missed_opportunities`: the most valuable angles the available columns allowed but the
      report did not use (max 3, short phrases).
    - `chart_fit` (1–5): do the chart forms fit their jobs? (ranking → sorted bars, trend → line over
      ordered time, pivot → heatmap or few-series lines, relationship → scatter; no pies of many
      slices, no dual axes, no more than ~8 colors, titles state the takeaway). 3 if there are no charts.
    """

    depth: int
    perspectives: list[str]
    redundant_charts: int
    relevance: int
    missed_opportunities: list[str] = field(default_factory=list)
    chart_fit: int = 3


def _table(t: pd.DataFrame, n: int) -> str:
    return f"columns={list(map(str, t.columns))}\n{t.head(n).to_string(max_colwidth=40)}"


def digest(report) -> str:
    parts = [f"ANSWER TABLE ({len(report.answer_table)} rows): {_table(report.answer_table, 5)}"]
    for title, t in report.extra_tables.items():
        parts.append(f"EXTRA TABLE '{title}' ({len(t)} rows): {_table(t, 3)}")
    for c in report.charts:
        spec = c.vega_lite
        layers = spec.get("layer") or [spec]
        marks = [(lyr.get("mark") or {}).get("type") if isinstance(lyr.get("mark"), dict) else lyr.get("mark") for lyr in layers]
        enc = {k: v.get("field") for lyr in layers for k, v in (lyr.get("encoding") or {}).items() if isinstance(v, dict) and v.get("field")}
        vals = (spec.get("data") or {}).get("values") or (layers[0].get("data") or {}).get("values") or []
        types = {k: v.get("type") for lyr in layers for k, v in (lyr.get("encoding") or {}).items() if isinstance(v, dict) and v.get("type")}
        parts.append(f"CHART '{c.title}': marks={marks} encoding={enc} types={types} points={len(vals)}")
    parts.append(f"SUMMARY: {report.summary}")
    if report.warnings:
        parts.append("WARNINGS: " + " | ".join(report.warnings))
    return "\n\n".join(parts)


TASK = """You are a senior data-analytics reviewer. Assess the analytical depth of the `report`
an analyst produced for the user's `question`, given the `available_columns` of the data they had.
Correctness is verified separately: do not re-check numbers. Return a `Judgement` right away
(no code needed beyond constructing it)."""


def judge_run(run: dict, columns: list[str], model: str) -> dict:
    """Judge one eval run (needs run['report']); returns the Judgement as a dict plus ids."""
    from lab import live  # imported here so worker processes load .env

    rep = run["report"]
    if rep is None:
        return {"id": run["id"], "rep": run["rep"], "error": "no report"}
    with live(model, max_cost=0.10, max_calls=4, max_iterations=4, trace=False), \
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


def judge_many(runs: list[dict], model: str, workers: int = 6) -> list[dict]:
    """Judge runs (each needs 'id', 'rep', 'report') in worker processes; adds 'question' if missing."""
    from concurrent.futures import ProcessPoolExecutor
    from evalcore import ALL_CASES
    cases = {c.id: c for c in ALL_CASES}
    for r in runs:
        r.setdefault("question", cases[r["id"]].question)
    cols = {cid: columns_of(cases[cid]) for cid in {r["id"] for r in runs}}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_job, runs, [cols[r["id"]] for r in runs], [model] * len(runs)))

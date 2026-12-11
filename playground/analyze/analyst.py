"""The analyze-phase agent: raw rows + question + semantic context → final table, extra analytics, charts.

Phase 1 (another agent) already produced `sql` and ran it; we receive its result as a DataFrame.
JAZ writes pandas code in a sandboxed REPL (imports allow-listed, no file I/O, no timeout
override) and must return an `AnalysisReport`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import pandas as pd

from jaz import ConfigOverride, invoke
from jaz.hooks import Hook, ReturnType, ValidateReturn
from jaz.hooks.effects import DeleteCode
from jaz.repl import PythonREPL

ALLOWED_IMPORTS = ["pandas", "numpy", "math", "statistics", "datetime", "json"]
# Harmless stdlib modules the agent reached for in eval runs (no filesystem, network or processes).
EXTRA_STDLIB = ["re", "collections", "itertools", "functools", "operator", "decimal", "calendar"]

TIPS = """

Tips:
- After any reshape (pivot, merge, groupby, rename), check the real column labels before selecting
  columns; pivot labels may be ints (2012) rather than strings ('2012').
- Datetime columns are already parsed; check `data.dtypes` before converting."""


@dataclass
class Chart:
    """One chart as a Vega-Lite v5 spec (a JSON-serializable dict).

    The spec must embed its data inline (`"data": {"values": [...records...]}`), so it renders
    on its own. Build the records with `df.to_dict("records")` from a small, already-aggregated
    frame (never the raw rows). Values must be plain Python numbers and strings.
    """

    title: str
    vega_lite: dict


@dataclass
class AnalysisReport:
    """The result of the analysis.

    - `answer_table`: the table that directly answers the user's question: aggregated, sorted
      and limited as asked, with human-readable column names. Metric columns are numbers rounded to 2 decimals.
    - `extra_tables`: further analytics worth showing beside the answer (pivots, breakdowns,
      comparisons), keyed by a short title. Keep each one small.
    - `charts`: 1 to 3 charts that make the answer and the insights easy to see.
    - `summary`: 2 to 5 sentences answering the question in plain language, with the key numbers.
    - `assumptions`: every interpretation you made (metric definition, period, tie handling,
      data caveats), one short line each.
    - `warnings`: problems with the data or the SQL that limit or change the answer, one short
      line each. Examples: the SQL does not match the question (a different period, filter or
      grain), columns needed for the question are missing, duplicate rows inflate totals, or the
      data is empty. If `data` cannot answer the question, say exactly what the fetch step must
      add, and do not invent numbers. Leave it empty when there is nothing to warn about.
    - `answer_status`: "answered" (the default), "partial" (only part of the question can be answered),
      "no_data" (the extract is empty for what was asked) or "not_answerable" (a needed column or
      measure is missing). The user sees it as a status banner above the report.
    - `next_step`: when the status is not "answered": ONE concrete instruction for the fetch step (the
      column, join, filter or period to change) and the closest question this data CAN answer. Empty otherwise.
    """

    answer_table: pd.DataFrame
    summary: str
    extra_tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    charts: list[Chart] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    answer_status: str = "answered"
    next_step: str = ""


TASK = """You are the analysis step of a text-to-SQL analytics system.
A previous step translated the user's question into a raw SQL query (joins, filters, no
aggregation) and ran it; its rows are in `data`. Your job: compute the answer with pandas.

User question: `question`
SQL that produced `data`: `sql`
Semantic context (schema and canonical metric definitions, follow them exactly): `semantic`

Work in steps: inspect `data` (dtypes, shape, duplicates and grain) before aggregating, compute
the answer, sanity-check it, then add extra analytics and charts a business analyst would find useful for
this question. Return an `AnalysisReport`, with charts built from the provided `Chart` class."""

# v3 base task, written for a small fast model (Qwen flash): short sentences, one idea per line,
# explicit inputs, a ranked definition of "good", and one weak/strong contrast instead of abstract advice.
# The playbook (workflow, tips, skills) adds the how; this text only says what and why.
TASK_V3 = """You are the analysis step of a text-to-SQL analytics system. An earlier step turned the
user's question into SQL (joins and filters, no aggregation) and ran it. Its rows are in `data`.
You write pandas code in this Python REPL, one cell per step, and finish by returning an `AnalysisReport`.

Inputs (already defined as variables):
- `question`: what the user asked.
- `sql`: the query that produced `data`. Its column aliases are the column names of `data`.
- `semantic`: schema notes and the official metric definitions. Use these definitions exactly.
- `data`: a pandas DataFrame of raw rows. It usually has many more columns than the question
  needs: dates, places, customer and product attributes. They are there for you to use.
- `Chart`, `AnalysisReport`: the classes you return. Do not import them.

A good report, in order of importance:
1. Correct: the official metric, the right grain and period, on cleaned data.
2. Explained: it shows WHY the answer looks the way it does, using the extra columns:
   what drives it (volume or price, few big items or many small ones), how it changes over time,
   and where it differs by segment.
3. Honest: every interpretation and cleaning choice is in `assumptions`; every data problem
   (duplicates removed, rows dropped, the SQL not matching the question, a missing column)
   is in `warnings`, with a count.

Write the summary as findings, not descriptions. Each sentence states a fact with a number and,
when the data shows it, a comparison or a reason.
- Weak: "The chart shows revenue by region."
- Strong: "North leads with 41% of revenue; it wins on order count (2.1x the median region), not on price."
"""


FOLLOW_UP = """

This is a follow-up. `previous` is the `AnalysisReport` you returned for an earlier request on the
same `data`. The user question above is the new request. Return the full updated report: keep
the previous answer table, tables and charts unless the request changes them, and add or
change what it asks for. Update the summary to cover the request."""


FOLLOW_UP_KEEP = """
Build on `previous`, do not redo it: start from copies (`answer_table = previous.answer_table.copy()`,
`extra_tables = dict(previous.extra_tables)`, `charts = list(previous.charts)`) and never recompute
what it already holds. Add the new tables/charts it asks for. If the request changes the answer
itself, put the new answer in `answer_table` and keep the previous one unchanged in `extra_tables`."""


def _same_table(a: pd.DataFrame, b: pd.DataFrame) -> bool:
    """Same values (2-decimal tolerance), ignoring index, column names and dtypes."""
    if a.shape != b.shape:
        return False
    for x, y in zip(a.reset_index(drop=True).T.values, b.reset_index(drop=True).T.values):
        xn, yn = pd.to_numeric(pd.Series(x), errors="coerce"), pd.to_numeric(pd.Series(y), errors="coerce")
        if xn.notna().all() and yn.notna().all():
            if not ((xn - yn).abs() <= 0.011 + 1e-9 * yn.abs()).all():
                return False
        elif not (pd.Series(x).astype(str).str.strip() == pd.Series(y).astype(str).str.strip()).all():
            return False
    return True


def keep_previous_guard(previous: AnalysisReport):
    """Follow-up validator: the previous answer table survives unchanged and no chart is dropped."""
    def check(report: AnalysisReport) -> None:
        tables = [report.answer_table, *report.extra_tables.values()]
        if not any(isinstance(t, pd.DataFrame) and _same_table(previous.answer_table, t) for t in tables):
            raise ValueError("follow-up must keep the previous answer table unchanged: use `previous.answer_table` "
                             "as `answer_table` (or, if the request changes the answer, keep it in `extra_tables`) "
                             "instead of recomputing it")
        if len(report.charts) < len(previous.charts):
            raise ValueError(f"follow-up dropped charts ({len(previous.charts)} before, {len(report.charts)} now): "
                             "start from `charts = list(previous.charts)` and append")
    return check


def _validate(report: AnalysisReport) -> None:
    if not isinstance(report.answer_table, pd.DataFrame):
        raise ValueError("answer_table must be a pandas DataFrame")
    if report.answer_table.empty and not report.warnings:
        raise ValueError("answer_table is empty; if the data cannot answer the question, explain why in `warnings`")
    if not report.summary.strip():
        raise ValueError("summary is empty")
    for name, t in report.extra_tables.items():
        if not isinstance(t, pd.DataFrame):
            raise ValueError(f"extra_tables[{name!r}] is not a DataFrame")
    for c in report.charts:
        if not isinstance(c, Chart):
            raise ValueError(f"charts must hold the provided `Chart` class, got {type(c).__name__}; do not define your own")
        spec = c.vega_lite
        try:
            json.dumps(spec)
        except TypeError as e:
            raise ValueError(f"chart {c.title!r} is not JSON-serializable ({e}); convert numpy values to Python ones") from None
        if "mark" not in spec and "layer" not in spec and not any(k in spec for k in ("hconcat", "vconcat", "concat")):
            raise ValueError(f"chart {c.title!r} has no 'mark' (or 'layer'/'concat')")
        if not (spec.get("data") or {}).get("values") and "layer" not in spec:
            raise ValueError(f"chart {c.title!r} must embed data as data.values")


@dataclass(frozen=True)
class Opts:
    """Step-saving switches. Defaults = the v1 baseline."""

    strip_tool_tags: bool = False  # remove leaked native tool-call tags before the code runs
    reject_return_after_print: bool = True  # JAZ default: a `return` in a step that printed is rejected
    extra_stdlib: bool = False  # allow EXTRA_STDLIB imports too
    parse_dates: bool = False  # hand over ISO date text columns as datetime64 (fetch→analyze type contract)
    tips: bool = False  # append TIPS to the task
    keep_previous: bool = False  # follow-ups: build on copies of `previous` (prompt) + guard in the validator
    normalize_columns: bool = False  # "Table.Column" -> "Column" where the bare name is unique
    profile: bool = False  # put a deterministic data profile (roles, ranges, row key) in the prompt
    chart_lint: bool = False  # reject chart-form mistakes (dual axis, pie > 6, > 8 colors, missing fields)
    theme: bool = False  # strip agent styling from charts and apply the design theme (after return)
    task_v3: bool = False  # TASK_V3 (written for Qwen flash) instead of TASK
    cleaning_guard: bool = False  # profile saw duplicate copies -> the report must mention them
    present: bool = False  # status/next_step contract enforced, empty extra tables dropped (2026-12-11)
    planner: bool = False  # 6b: idea -> reflect -> plan LLM calls before the agent; it works through `tasks`


VARIANTS = {
    "baseline": Opts(),
    "strip": Opts(strip_tool_tags=True),
    "noreject": Opts(reject_return_after_print=False),
    "both": Opts(strip_tool_tags=True, reject_return_after_print=False),
    "keep": Opts(strip_tool_tags=True, reject_return_after_print=False, keep_previous=True),
    "v21": Opts(strip_tool_tags=True, reject_return_after_print=False, keep_previous=True, normalize_columns=True),
    "v22": Opts(strip_tool_tags=True, reject_return_after_print=False, keep_previous=True, normalize_columns=True,
                profile=True, chart_lint=True, theme=True),
    "v23": Opts(strip_tool_tags=True, reject_return_after_print=False, keep_previous=True, normalize_columns=True,
                profile=True, chart_lint=True, theme=True, task_v3=True, cleaning_guard=True),
    "v25": Opts(strip_tool_tags=True, reject_return_after_print=False, keep_previous=True, normalize_columns=True,
                profile=True, chart_lint=True, theme=True, task_v3=True, cleaning_guard=True, present=True),
    "v24": Opts(strip_tool_tags=True, reject_return_after_print=False, keep_previous=True, normalize_columns=True,
                profile=True, chart_lint=True, theme=True, task_v3=True, cleaning_guard=True, planner=True),
    "r2": Opts(strip_tool_tags=True, reject_return_after_print=False, extra_stdlib=True, parse_dates=True, tips=True),
}

def table_prefix_renames(df: pd.DataFrame) -> dict[str, str]:
    """Rename "Table.Column" to "Column" when no other column has, or would get, that bare name.
    Wide extracts (`SELECT a.*, b.*`) qualify names to keep them unique; the analyst then guesses
    the bare names and burns steps on KeyErrors. Ambiguous names (Name, UnitPrice) stay qualified."""
    bare = [str(c).rsplit(".", 1)[-1] for c in df.columns]
    counts = {b: bare.count(b) for b in bare}
    return {c: b for c, b in zip(df.columns, bare) if "." in str(c) and counts[b] == 1}


def normalize_columns(df: pd.DataFrame, sql: str) -> tuple[pd.DataFrame, str]:
    """Apply `table_prefix_renames` to the data AND to the quoted aliases in the SQL, so the two
    agree: with only the data renamed, the analyst copied the qualified aliases from the SQL text
    and hit KeyErrors (v2.1 first run)."""
    ren = table_prefix_renames(df)
    for old, new in ren.items():
        sql = sql.replace(f'"{old}"', f'"{new}"')
    return (df.rename(columns=ren) if ren else df), sql


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")


def parse_date_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Convert text columns whose non-null values are all ISO dates to datetime64. Nothing else changes."""
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == object or pd.api.types.is_string_dtype(out[c]):
            vals = out[c].dropna().astype(str)
            if len(vals) and vals.str.match(_ISO_DATE).all():
                out[c] = pd.to_datetime(out[c])
    return out


class StripToolTags(Hook):
    """Qwen (and DeepSeek) sometimes leak markup into the code it writes: its native tool-call tags
    (`</parameter>`, `<tool_call>`, `<invoke>`, ...) or a nested ```python fence. Such a line is never
    valid Python, and it fails the whole step with SyntaxError. Delete those lines from the parsed
    code before it runs (REPLExecEnter + DeleteCode). The agent's history keeps its raw response."""

    # DeepSeek V4 leaks its DSML tool markup the same way: `</｜｜DSML｜｜ parameter>` (fullwidth bars, U+FF5C).
    JUNK_LINE = re.compile(r"^[ \t]*(?:</?(?:[｜|]+DSML[｜|]+[ \t]*)?[A-Za-z_][\w:.-]*(?:[ \t=][^>\n]*)?/?>|```[\w-]*)[ \t]*(?:\n|$)", re.M)

    def __init__(self):
        super().__init__()
        self.stripped = 0

    def on_repl_exec_enter(self, event):
        hits = list(self.JUNK_LINE.finditer(event.code or ""))
        self.stripped += len(hits)
        return [DeleteCode(m.start(), m.end()) for m in hits]


def sandbox(opts: Opts = Opts()) -> PythonREPL:
    return PythonREPL(
        allowed_imports=ALLOWED_IMPORTS + (EXTRA_STDLIB if opts.extra_stdlib else []),
        allow_timeout_pragma=False,
        exec_timeout=30,
        exec_memory_limit=2 * 1024**3,
        reject_finish_on_printed_output=opts.reject_return_after_print,
    )


def analyze(
    question: str,
    sql: str,
    data: pd.DataFrame,
    semantic: str,
    previous: AnalysisReport | None = None,
    opts: Opts = Opts(),
    guidance: str = "",
    skills=None,
) -> AnalysisReport:
    """One analyze-node call. Stateless: a follow-up passes the earlier report as `previous`."""
    if opts.normalize_columns:
        data, sql = normalize_columns(data, sql)
    if opts.parse_dates:
        data = parse_date_columns(data)
    inputs = dict(question=question, sql=sql.strip(), data=data, semantic=semantic, Chart=Chart)
    if previous is not None:
        inputs["previous"] = previous
    guard = keep_previous_guard(previous) if opts.keep_previous and previous is not None else None
    dup_hint = False
    if opts.cleaning_guard and previous is None:
        from dataprofile import row_key_candidates
        dup_hint = any("duplicate copies" in k for k in row_key_candidates(data))

    def validator(report: AnalysisReport) -> None:
        _validate(report)
        if guard is not None:
            guard(report)
        if opts.chart_lint:
            from theme import lint_chart
            new = report.charts[len(previous.charts):] if previous is not None and opts.keep_previous else report.charts
            problems = [p for c in new for p in lint_chart(c.title, c.vega_lite)]
            if problems:
                raise ValueError("fix these charts (form only; styling is applied by the system):\n- " + "\n- ".join(problems[:6]))
        if opts.present:
            st_ = str(report.answer_status).strip().lower()
            if st_ not in ("answered", "partial", "no_data", "not_answerable"):
                raise ValueError('answer_status must be one of "answered", "partial", "no_data", "not_answerable"')
            if len(report.answer_table) == 0 and st_ == "answered":
                raise ValueError('the answer table is empty: set answer_status ("no_data", "not_answerable" or "partial") '
                                 "and next_step (what the fetch step must change, and the closest question the data can answer)")
            if st_ != "answered" and len(str(report.next_step).strip()) < 20:
                raise ValueError("answer_status is not \"answered\": write next_step = ONE concrete instruction for the fetch "
                                 "step (column, join, filter or period to change) and the closest question this data CAN answer")
        if dup_hint and not re.search(r"duplicat", " ".join(report.warnings + report.assumptions), re.I):
            raise ValueError("the data profile found duplicate copies of rows: say in `warnings` how many duplicate "
                             "rows you found and what you did with them (and in `assumptions` which key you used)")
    if skills is not None:  # a playbook.make_library(...) object, read on demand
        inputs["skills"] = skills
    hooks = [StripToolTags()] if opts.strip_tool_tags else []
    profile_txt = ""
    if opts.profile:
        from dataprofile import profile as _profile
        profile_txt = ("\n\nData profile of `data` (computed by the system; trust it, no need to re-inspect "
                       "dtypes/nulls/ranges; column names are exact):\n" + _profile(data))
    plan = None
    tasks_txt = ""
    if opts.planner:
        from jaz import get_config
        from dataprofile import profile as _profile
        from planner import Planner, render_tasks
        guide_cards = ("analysis-angles", "insight-tables", "insight-checks", "change-attribution", "chart-forms")  # missing cards are skipped
        guide = "\n\n".join(f"## {n}\n{c}" for n in guide_cards if skills is not None and (c := skills.card(n)))
        plan = Planner(get_config().llm.model_info.name).plan(question, sql, _profile(data), guide, previous)
        inputs["tasks"] = plan["tasks"]
        check = ("" if plan["answerable"] == "yes" else
                 f"\nPlanner check: the data CANNOT fully answer the question ({'; '.join(plan['missing']) or 'see task 1'}). "
                 "Do not compute the asked measure or any stand-in for it; warn exactly what the fetch step must add.")
        tasks_txt = ("\n\nTasks (a plan made for you before you started; also in the variable `tasks`). "
                     "Work through them in order:" + check + "\n" + render_tasks(plan["tasks"])
                     + "\nThe task steps say WHAT to compare; you decide HOW. Your tips and skill cards win over any "
                       "step that contradicts them (row grain, duplicates, metric definitions).")
    with ConfigOverride(repl=sandbox(opts)):
        report = invoke(
            ReturnType(AnalysisReport),
            ValidateReturn(validator, max_failures=3),
            *hooks,
            task=(TASK_V3 if opts.task_v3 else TASK)
            + profile_txt
            + (TIPS if opts.tips else "")
            + (f"\n\nGuidance learned from past runs (follow it):\n{guidance.strip()}" if guidance.strip() else "")
            + tasks_txt
            + (FOLLOW_UP if previous is not None else "")
            + (FOLLOW_UP_KEEP if previous is not None and opts.keep_previous else ""),
            **inputs,
        )
    if opts.present:  # a table with no rows only looks like a failure: drop it
        report.extra_tables = {k: v for k, v in report.extra_tables.items() if len(v) > 0}
        report.answer_status = str(report.answer_status).strip().lower()
    if plan is not None:
        report.plan = plan  # dynamic attribute: kept in pickles, shown in the review HTML
    if opts.theme:
        from theme import apply_theme
        report.charts = [Chart(title=c.title, vega_lite=apply_theme(c.vega_lite)) for c in report.charts]
    return report


DEFAULT_VARIANT = "v25"  # v23 + status/next_step contract (2026-12-11); was v23


def analyze_default(question: str, sql: str, data: pd.DataFrame, semantic: str,
                    previous: AnalysisReport | None = None) -> AnalysisReport:
    """The analyze node with the anchored defaults: variant v25 + the default playbook and skills library.
    The caller provides the LLM (e.g. `with live(QWEN): ...`)."""
    from playbook import load_default, make_library
    pb = load_default()
    return analyze(question, sql, data, semantic, previous=previous, opts=VARIANTS[DEFAULT_VARIANT],
                   guidance=pb.guidance(), skills=make_library(pb.skill_dict()))

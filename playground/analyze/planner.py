"""Harness 6b: idea -> plan -> execute.

Before the JAZ analyst runs, two plain LLM calls (no REPL) prepare its work:
  1. PROPOSE (high temperature) suggests varied analysis ideas from the question, the SQL, the data
     profile and the analysis guide; a REFLECT call (low temperature) critiques them with a fixed
     checklist, drops/fixes weak ones and adds missing angles. Up to `reflect_rounds` rounds.
  2. PLAN (low temperature) consolidates the surviving ideas into 4-6 ordered, concrete tasks.
The JAZ agent then works through `tasks` (analyst.TASK_LOOP_WORKFLOW).

The prompts are written for a small, fast model: one job per call, short numbered rules, the exact
output format with an example, a checklist instead of judgment calls, and JSON-only replies.
"""

from __future__ import annotations

import json
import re
import time

from jaz.llm import LiteLLM

PROPOSE_SYSTEM = """You are a business data analyst. You suggest analyses. You do NOT write code.

You get:
- QUESTION: what the user asked.
- SQL: the query that fetched the rows.
- DATA PROFILE: the columns of the data, their roles (dates, dimensions, measures, ids), ranges and top values.
- GUIDE: what good analysis angles look like.

Your job: BRAINSTORM. Suggest as many different analyses (tables or charts) as you can that help the
user understand the answer. More ideas is better here: a reviewer will remove the weak ones later,
so do not hold back and do not stop early.

How to brainstorm (do all 3 passes):
Pass A. Go through the angles below one by one, using the methods in the GUIDE. For each angle, write every idea you can find.
Pass B. Go through every column in the DATA PROFILE that is not in the answer (dates, places,
        customers, products, categories, employees, measures). For each one, ask: "can this column
        explain the answer?" If yes, write an idea that uses it.
Pass C. Combine: split the biggest group, the biggest change or the outlier you expect by another
        column; compare the top group with the second; look at the extremes (best vs worst).

Rules:
1. Idea 1 is the direct answer to the QUESTION, exactly as asked.
2. Every other idea must use one of these angles:
   - drivers: WHY the answer looks like this (for example metric = number of orders x value per order).
   - change: how it changed over time (needs a date column with 2 or more periods).
   - segment: where it differs by a place, customer or category column NOT used in the answer.
   - concentration: how much the top items or customers make up.
   - distribution: spread, median, outliers (good for averages and durations).
   - drilldown: split the biggest group or the biggest change to find the cause.
   - explanations: test two competing explanations side by side and say which wins (volume vs value
     per event, breadth vs intensity, rank by one measure vs another, new vs existing, mix vs rate).
   - checks: a quick test from the GUIDE that may reveal something (outstanding leader or near tie,
     evenness, laggard, share shift, change point, outlier, two measures that move together).
   - attribution: which segments explain a change between two periods (share of the change), and for
     averages or ratios whether mix or rate moved.
3. Use only column names from the DATA PROFILE. Copy them exactly, letter by letter.
4. Use many different columns from the profile, not only the columns in the question.
5. Two ideas with the same grouping and the same measure are the SAME idea. Do not repeat.
6. Be concrete: name the grouping columns, the measure and how to compute it.

Reply with ONLY a JSON array inside a ```json block. Each item has exactly these keys:
{"title": "...", "angle": "answer|drivers|change|segment|concentration|distribution|drilldown|explanations|checks|attribution",
 "output": "table|chart", "columns": ["exact column names"], "method": "how to compute, one or two sentences",
 "why_it_helps": "what the user learns, one sentence"}

Example item:
{"title": "Revenue gap between the top 2 groups: orders vs value per order", "angle": "drivers", "output": "table",
 "columns": ["Category", "OrderId", "UnitPrice", "Quantity"], "method": "Per group: revenue, number of distinct orders, revenue per order. Compare group 1 with group 2.",
 "why_it_helps": "Shows if the leader wins on more orders or on bigger orders."}"""

REFLECT_SYSTEM = """You are a strict reviewer of analysis ideas. You do NOT write code.

You get the QUESTION, the DATA PROFILE and a list of IDEAS (JSON).
Check every idea with these 5 questions:
1. RELEVANT: does it help answer or explain the QUESTION?
2. NEW: is it different from every other idea (not the same grouping and measure again)?
3. POSSIBLE: do all its columns exist in the DATA PROFILE, with the exact names?
4. EXPLAINS: does it explain the answer (why, what changed, where it differs), not only show it again?
5. CLEAR: is the method concrete enough for a programmer to build it?

Keep an idea only if it passes all 5. If an idea fails only POSSIBLE or CLEAR, fix it (correct column
names, concrete method) and keep it. Always keep the idea with angle "answer".
Then look at what is MISSING: if no idea explains WHY (drivers), or no idea uses an available date
column for change, add one idea for that angle (only if the profile has the columns).

Reply with ONLY a JSON object inside a ```json block:
{"ideas": [the kept and fixed ideas, same keys as the input, best first],
 "dropped": [{"title": "...", "reason": "which check failed"}],
 "added": ["titles of ideas you added"],
 "changed": true or false}
"changed" is false only if you kept every idea unchanged and added nothing."""

PLAN_SYSTEM = """You turn analysis ideas into a short task list for a pandas programmer. You do NOT write code.

You get the QUESTION, the DATA PROFILE and the reviewed IDEAS (JSON).

First, check if the data can answer the QUESTION. Do these 3 checks:
1. MEASURE: write down the measure the QUESTION asks for (for example revenue, profit, margin, count,
   average delivery days). Find every column needed to compute it in the DATA PROFILE.
   Profit and margin need a cost column. Revenue needs price and quantity (or an amount column).
   If a needed column is not in the profile, the measure is MISSING.
2. PERIOD AND FILTER: does the SQL keep the period and filters the QUESTION asks for? A different year
   or filter means the data covers something else.
3. ROWS: does the profile say the extract is empty?
Set "answerable": "yes" only if all 3 checks pass. Otherwise "partly" or "no", and list what is missing.

Then make the task list. Choose the tasks that explain the answer best; quality matters more than quantity.
- If answerable is "yes": task 1 is the answer table, exactly what the QUESTION asks (the right rows,
  sorted, limited). It must also show the measure used to rank, filter or sort the rows (for example
  the total that defines "top 5"), next to anything else the question asks for. Then the tasks from the ideas that explain the answer best, with different angles.
- If answerable is "partly" or "no": task 1 is "Check what the data covers and warn". NEVER plan the
  missing measure, and never plan a stand-in for it (no proxy, no estimate). The other tasks show
  only what the data really has, and every title starts with "Context:".
- Make a chart only where a picture shows the finding better than the table. A chart task names the table it draws from.

Reply with ONLY a JSON object inside a ```json block, with exactly these keys:
{"answerable": "yes|partly|no",
 "missing": ["what the data lacks, for example 'cost column for profit'"],
 "tasks": [
   {"id": 1, "title": "...", "output": "answer_table|extra_table|chart",
    "columns": ["exact column names from the profile"],
    "steps": "WHAT to compare, 1 to 3 short sentences (the programmer decides the code)",
    "chart": null or {"form": "bar|line|heatmap|scatter|stacked_bar", "x": "...", "y": "...", "color": "... or null", "from_task": 2},
    "finding": "the sentence to write in the summary, with {placeholders} for numbers"}
 ]}

Example task:
{"id": 2, "title": "Why the top group leads: orders vs value per order", "output": "extra_table",
 "columns": ["Category", "OrderId", "UnitPrice", "Quantity"],
 "steps": "Revenue = UnitPrice * Quantity per row. Group by Category: sum revenue, count distinct OrderId, revenue per order. Sort by revenue.",
 "chart": null,
 "finding": "{top} leads because it has {x}x more orders than {second}, not bigger orders"}"""

FOLLOW_UP_NOTE = """

This is a FOLLOW-UP request on the same data. The previous report already has these tables and charts:
{existing}
Suggest ideas ONLY for the new request, plus a few ideas that explain what the new request shows.
Do not repeat what the previous report already has."""


def _json(text: str):
    m = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    body = m.group(1) if m else text
    start = min([i for i in (body.find("["), body.find("{")) if i >= 0], default=-1)
    end = max(body.rfind("]"), body.rfind("}"))
    if start < 0 or end < start:
        raise ValueError("no JSON found")
    return json.loads(body[start:end + 1])


# Optional output caps (OFF by default: the user wants to try the planner uncapped first). If needed later,
# the anchored default harness averages 2.93 extra tables and 2.14 charts per report on holdout x3
# (out/holdout_v2_20261210_203706/qwen_pb_meta_20261210_170947@v23): e.g. {"answer_table": 1, "extra_table": 3, "chart": 2}.
DEFAULT_CAPS: dict[str, int] | None = None


def cap_tasks(tasks: list[dict], caps: dict[str, int] | None = DEFAULT_CAPS) -> list[dict]:
    """Keep tasks in plan order (best first) until each output type reaches its cap; no caps = keep all."""
    if not caps:
        return list(tasks)
    seen: dict[str, int] = {}
    kept = []
    for t in tasks:
        kind = str(t.get("output", "extra_table"))
        if seen.get(kind, 0) < caps.get(kind, caps.get("extra_table", 10**6)):
            seen[kind] = seen.get(kind, 0) + 1
            kept.append(t)
    return kept


class Planner:
    def __init__(self, model: str, propose_temperature: float = 1.0, low_temperature: float = 0.2,
                 reflect_rounds: int = 4, caps: dict[str, int] | None = None, timeout: int = 240):
        self.model = model
        self.hot = LiteLLM(model=model, temperature=propose_temperature, timeout=timeout)
        self.cold = LiteLLM(model=model, temperature=low_temperature, timeout=timeout)
        self.reflect_rounds = reflect_rounds
        self.caps = caps
        self.log: list[dict] = []

    def _call(self, llm: LiteLLM, system: str, user: str, stage: str):
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for attempt in range(2):
            t0 = time.time()
            r = llm.complete(msgs)
            self.log.append({"stage": stage, "secs": round(time.time() - t0, 1), "prompt_tokens": r.prompt_tokens,
                             "completion_tokens": r.completion_tokens})
            try:
                return _json(r.content or "")
            except (ValueError, json.JSONDecodeError) as e:
                msgs += [{"role": "assistant", "content": r.content or ""},
                         {"role": "user", "content": f"Your reply was not valid JSON ({e}). Reply again with ONLY the JSON inside a ```json block."}]
        raise ValueError(f"{stage}: no valid JSON after a retry")

    def plan(self, question: str, sql: str, profile: str, guide: str, previous=None) -> dict:
        ctx = f"QUESTION:\n{question}\n\nSQL:\n{sql}\n\nDATA PROFILE:\n{profile}"
        note = ""
        if previous is not None:
            existing = "\n".join([f"- answer table: {list(previous.answer_table.columns)}"]
                                 + [f"- table: {t}" for t in previous.extra_tables] + [f"- chart: {c.title}" for c in previous.charts])
            note = FOLLOW_UP_NOTE.format(existing=existing)
        ideas = self._call(self.hot, PROPOSE_SYSTEM + note, f"{ctx}\n\nGUIDE:\n{guide}", "propose")
        reviews = []
        for i in range(self.reflect_rounds):
            rv = self._call(self.cold, REFLECT_SYSTEM + note, f"{ctx}\n\nIDEAS:\n{json.dumps(ideas, indent=1)}", f"reflect{i + 1}")
            reviews.append({k: rv.get(k) for k in ("dropped", "added", "changed")})
            ideas = rv.get("ideas") or ideas
            if not rv.get("dropped") and not rv.get("added"):  # nothing dropped or added: converged
                break
        out = self._call(self.cold, PLAN_SYSTEM + note, f"{ctx}\n\nIDEAS:\n{json.dumps(ideas, indent=1)}", "plan")
        if isinstance(out, list):  # old shape: tasks only
            out = {"answerable": "yes", "missing": [], "tasks": out}
        answerable = str(out.get("answerable", "yes")).lower().strip()
        missing = [str(m) for m in (out.get("missing") or [])]
        tasks = cap_tasks([t for t in (out.get("tasks") or []) if isinstance(t, dict)], self.caps)
        if answerable != "yes":  # enforce the lock in code: never let a plan carry a stand-in answer
            gap = "; ".join(missing) or "see the checks"
            warn = {"id": 1, "title": "Check what the data covers and warn", "output": "answer_table", "columns": [],
                    "steps": f"Do NOT compute the asked measure or any stand-in. Return an empty or partial answer table. Missing: {gap}.",
                    "chart": None, "finding": f"The data cannot answer the question as asked: {gap}."}
            rest = [t for t in tasks if t.get("output") != "answer_table"]
            for t in rest:
                if not str(t.get("title", "")).lower().startswith("context"):
                    t["title"] = "Context: " + str(t.get("title", ""))
            tasks = [warn] + rest
        for i, t in enumerate(tasks, 1):
            t["id"] = i
        return {"answerable": answerable, "missing": missing, "ideas": ideas, "reviews": reviews, "tasks": tasks,
                "calls": self.log, "secs": round(sum(c["secs"] for c in self.log), 1)}


def render_tasks(tasks: list[dict]) -> str:
    lines = []
    for t in tasks:
        chart = t.get("chart")
        ch = f" Chart: {chart.get('form')} x={chart.get('x')} y={chart.get('y')}" + (f" color={chart.get('color')}" if chart.get("color") else "") + f" (from task {chart.get('from_task')})." if isinstance(chart, dict) else ""
        lines.append(f"{t.get('id')}. [{t.get('output')}] {t.get('title')}\n   columns: {t.get('columns')}\n   steps: {t.get('steps')}{ch}\n   finding to state: {t.get('finding')}")
    return "\n".join(lines)

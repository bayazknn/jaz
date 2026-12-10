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

Your job: suggest 8 different analyses (tables or charts) that help the user understand the answer.

Rules:
1. Idea 1 is the direct answer to the QUESTION, exactly as asked.
2. Ideas 2-8 must each use one of these angles:
   - drivers: WHY the answer looks like this (for example metric = number of orders x value per order).
   - change: how it changed over time (needs a date column with 2 or more periods).
   - segment: where it differs by a place, customer or category column NOT used in the answer.
   - concentration: how much the top items or customers make up.
   - distribution: spread, median, outliers (good for averages and durations).
   - drilldown: split the biggest group or the biggest change to find the cause.
3. Use only column names from the DATA PROFILE. Copy them exactly, letter by letter.
4. Use many different columns from the profile, not only the columns in the question.
5. Two ideas with the same grouping and the same measure are the SAME idea. Do not repeat.
6. Be concrete: name the grouping columns, the measure and how to compute it.

Reply with ONLY a JSON array inside a ```json block. Each item has exactly these keys:
{"title": "...", "angle": "answer|drivers|change|segment|concentration|distribution|drilldown",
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
Make 4 to 6 tasks:
- Task 1 is always the answer table, exactly what the QUESTION asks (the right rows, sorted, limited).
- Then 3 to 5 tasks from the ideas that explain the answer best. Prefer different angles.
- At most 3 tasks make a chart. A chart task names the table it draws from.
- If the data cannot fully answer the QUESTION (the SQL uses another period or filter, or the needed
  measure is not in the profile), task 1 is: "Check what the data covers and warn". Then the other
  tasks are context, with titles that say "context". Never plan an invented answer.

Each task has exactly these keys:
{"id": 1, "title": "...", "output": "answer_table|extra_table|chart",
 "columns": ["exact column names from the profile"],
 "steps": "how to compute it in pandas words, 1 to 3 short sentences",
 "chart": null or {"form": "bar|line|heatmap|scatter|stacked_bar", "x": "...", "y": "...", "color": "... or null", "from_task": 2},
 "finding": "the sentence to write in the summary, with {placeholders} for numbers"}

Example task:
{"id": 2, "title": "Why the top group leads: orders vs value per order", "output": "extra_table",
 "columns": ["Category", "OrderId", "UnitPrice", "Quantity"],
 "steps": "Revenue = UnitPrice * Quantity per row. Group by Category: sum revenue, count distinct OrderId, revenue per order. Sort by revenue.",
 "chart": null,
 "finding": "{top} leads because it has {x}x more orders than {second}, not bigger orders"}

Reply with ONLY a JSON array of tasks inside a ```json block."""

FOLLOW_UP_NOTE = """

This is a FOLLOW-UP request on the same data. The previous report already has these tables and charts:
{existing}
Suggest ideas ONLY for the new request, plus 1 or 2 ideas that explain what the new request shows.
Do not repeat what the previous report already has."""


def _json(text: str):
    m = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    body = m.group(1) if m else text
    start = min([i for i in (body.find("["), body.find("{")) if i >= 0], default=-1)
    end = max(body.rfind("]"), body.rfind("}"))
    if start < 0 or end < start:
        raise ValueError("no JSON found")
    return json.loads(body[start:end + 1])


class Planner:
    def __init__(self, model: str, propose_temperature: float = 1.0, low_temperature: float = 0.2,
                 reflect_rounds: int = 2, timeout: int = 240):
        self.model = model
        self.hot = LiteLLM(model=model, temperature=propose_temperature, timeout=timeout)
        self.cold = LiteLLM(model=model, temperature=low_temperature, timeout=timeout)
        self.reflect_rounds = reflect_rounds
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
        tasks = self._call(self.cold, PLAN_SYSTEM + note, f"{ctx}\n\nIDEAS:\n{json.dumps(ideas, indent=1)}", "plan")
        if isinstance(tasks, dict):
            tasks = tasks.get("tasks", [])
        return {"ideas": ideas, "reviews": reviews, "tasks": tasks, "calls": self.log,
                "secs": round(sum(c["secs"] for c in self.log), 1)}


def render_tasks(tasks: list[dict]) -> str:
    lines = []
    for t in tasks:
        chart = t.get("chart")
        ch = f" Chart: {chart.get('form')} x={chart.get('x')} y={chart.get('y')}" + (f" color={chart.get('color')}" if chart.get("color") else "") + f" (from task {chart.get('from_task')})." if isinstance(chart, dict) else ""
        lines.append(f"{t.get('id')}. [{t.get('output')}] {t.get('title')}\n   columns: {t.get('columns')}\n   steps: {t.get('steps')}{ch}\n   finding to state: {t.get('finding')}")
    return "\n".join(lines)

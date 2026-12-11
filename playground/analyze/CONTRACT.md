# Fetch → analyze contract (v0, 2026-12-10)

What the **fetch** step (text-to-SQL agent) must hand to the **analyze** node (JAZ), and what the
analyze node derives for itself. Every rule here was learned from an eval: see `LEARNINGS.md`.

## The fetch step MUST

1. **Return rows, not answers.** Joins, filters and column selection only; no GROUP BY, HAVING or
   aggregates. The analyze node does the math in pandas.
2. **Select wide.** All columns of every joined table (`t.*`), not just the ones the question names.
   Extra dates and dimensions are where the extra angles come from. A narrow extract caps depth.
   Skip binary columns (pictures, blobs).
3. **Select the row key** of the finest table, such as a line id or order id + product id. Without it,
   duplicate copies can't be told apart from real repeated records, and the analyst must keep both.
4. **Alias every column uniquely and readably**, as `Column`, or `Table.Column` only when two tables
   share a name. The analyst reads column names **from the SQL text** as well as from the data. If
   anything renames columns in between, it must rewrite the SQL aliases too, or the analyst gets
   KeyErrors.
5. **Select names next to ids** for every dimension the user may ask about: supplier name and country,
   not just `SupplierID`. Ids without names cap the analysis and make follow-ups unanswerable.
6. **Keep the filters the question states**, such as period and segment. The analyze node checks
   them and warns when the SQL contradicts the question (wrong year or quarter, fan-out joins), but
   it can't recover rows that were never fetched.
7. **Send dates as ISO text or typed timestamps**, one format per column where possible. Mixed formats
   are tolerated but cost a step.

## The analyze harness DOES (deterministic code, before and after the agent)

| Step | Code | Why |
|---|---|---|
| Name normalization | `analyst.normalize_columns` | `Table.Column` → `Column` when unique, in data **and** SQL |
| Data profile in the prompt | `dataprofile.profile` | roles (date, dimension, measure, id), ranges, top values, nulls, row key or near-key (duplicate copies), fan-out keys, duplicate columns, numbers stored as text |
| Report validation | `analyst._validate` | types, non-empty, JSON-safe charts with embedded data |
| Follow-up guard | `analyst.keep_previous_guard` | previous answer kept unchanged, no chart dropped |
| Chart lint | `theme.lint_chart` | dual axis, pie > 6, > 8 colors, one-bar charts, fields missing from data |
| Chart theme | `theme.apply_theme` | one validated design: palette, marks, axes, tooltips, width. The agent never styles |

## The analyze node RETURNS

`AnalysisReport(answer_table, summary, extra_tables, charts, assumptions, warnings, answer_status, next_step)`:

- `answer_table` holds exactly what was asked. It is empty plus a warning when the data can't answer.
  It never holds a stand-in metric.
- `warnings` names what the fetch step should change (missing key, wrong period, fan-out, missing
  column). This is the feedback channel to the fetch agent.
- `answer_status`: "answered" | "partial" | "no_data" | "not_answerable" (v25, 2026-12-11). The graph routes on it.
- `next_step`: when not "answered", ONE concrete fetch fix (column, join or period) plus the closest question
  the data can answer. This is the input for a re-fetch edge (IDEAS 7a).
- A follow-up is a stateless call with `previous=` and returns the full updated report.

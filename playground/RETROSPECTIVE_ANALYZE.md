# Retrospective: the analyze phase (2026-12-09 → 2026-12-11)

The analyze node is phase 2 of the enterprise text-to-SQL analytics agent: **fetch** = SQL, **analyze** =
a JAZ pandas agent run as a graph node. This page fixes what we will use, the alternatives we measured,
and what is still open. The evidence for every claim is in `LEARNINGS.md` (61 commits on `lab`).
The next phase is **fetch** (SQL generation).

## 1. Decision: what the project uses

**`analyst.analyze_default(question, sql, data, semantic, previous=None)`** on **Qwen 3.8 Flash** (OpenRouter;
`hosted_vllm/` route in production, untested), with:

| Part | What | Where |
|---|---|---|
| Variant **v25** | tool-tag strip hook (Qwen and DeepSeek markup), return-after-print allowed, follow-up keep guard, column-name normalization (data **and** SQL), deterministic data profile in the prompt, chart lint, chart theme in code, task v3, cleaning guard, **answer_status / next_step contract** | `analyze/analyst.py` `VARIANTS["v25"]` |
| Playbook | workflow (3 REPL steps: inspect+compute → build+return) + tips | `analyze/playbooks/pb_default.json` |
| Skills library | 7 cards read on demand: analysis-angles, insight-tables, share-of-total, duplicates-and-row-keys, chart-forms, chart-no-redundancy, one-cell-report (+1 retired with a reason) | `analyze/skills_default/` |
| Output | `AnalysisReport(answer_table, summary, extra_tables, charts (Vega-Lite), assumptions, warnings, answer_status, next_step)` | `analyze/analyst.py` |
| Contract with fetch | `analyze/CONTRACT.md` | |

**What it delivers (holdout: 14 unseen wide cases on 2 databases × 3 runs):**

| Measure | Value |
|---|---|
| Pass (hard checks: traps, wrong SQL, empty data, follow-ups) | **42/42** |
| Steps (LLM calls) per run | ~2.3–2.7 (was 5.9 at the start; −57% from the playbook) |
| Depth / findings / insight (Claude-login judge, 1–5) | ~3.7 / 3.9 / 3.8 |
| Wall time | ~240–290 s/run, almost all Qwen hidden reasoning (~11k tokens/step) |
| Cost | ~$0.005–0.007/run |

## 2. Alternatives, measured (keep for later)

| Alternative | Result vs the default | Status | When to revisit |
|---|---|---|---|
| **DeepSeek V4.1 Flash** as analyst | ~10× faster (30 s/run), depth +0.2 pooled (not significant), +1 step | **First alternative** | When latency matters more than steps; tune the playbook for it first |
| Planner harness (idea → reflect → plan → execute, v24) | best findings (+0.29) but +371 s/run, 40/42; user preferred the default blind 8–4 | Kept, not default | Only with a stronger/faster model |
| Previous default (no status contract) | 42/42; loses on empty/unanswerable presentation | `pb_default_insight_v1.json` + v23 | Rollback |
| Sonnet as analyst | ~4 steps, ~$0.05/run, fast; checked on 5 cases only | Not measured on the holdout | When Qwen quality is the bottleneck |
| Amazon Ergo 1.0 | 40/42, +2.2 steps (prose replies run as code) | Rejected | — |
| Web skill cards (QuickInsights, contribution, mix-vs-rate) | insight −0.10 / −0.26; crowd out drivers and drill-downs | Rejected | Only if named in the workflow |
| Planner variants v1–v3 (unfixed) | dq +0.12 → −0.13, slower, fake-profit risk | Rejected | — |
| Meta-loop playbook rounds (Sonnet, Opus, Claude Code) | v1 worked (steps −57%, depth +0.24); later rounds plateau within noise | Tool kept (`11_meta_claude.py`) | With more/harder eval cases |

## 3. What worked

1. **Plan batching beat error fixing.** The step floor was the work plan, not mistakes: "one big inspect+compute
   cell, then build+return" cut steps 5.2 → 2.3. Error fixes alone (stdlib allow-list, date parsing) did nothing.
2. **Deterministic code around the agent.** Tag stripping, column normalization, the data profile (NW steps
   4.0 → 2.4), the chart theme and lint. Whatever can be code should be code; the LLM spends tokens on content.
3. **One generic card, named in the workflow, moved insight** (`insight-tables`: +0.24*, zero cost). Cards only
   in the catalog are rarely read; more methods in the prompt did **not** give Qwen more insight.
4. **Typed contract + validator.** `ReturnType` + `ValidateReturn` turned every rule (no proxy metric, keep the
   previous answer, status on empty answers) into a retry the agent fixes itself.
5. **Wide extracts + names next to ids** are what make extra angles possible; they don't add depth by themselves.

## 4. What did not work (and why)

- **More thinking steps** (planner, brainstorm, 4 review rounds) cost 2–3× time and lost depth or passes.
  A confident plan overrides the analyst's safety tips (fake profit).
- **Later meta-loop rounds**: 14 cases × 2 runs cannot see a 0.1 change. The meta-agent also dropped a card
  silently until the library was made append-only.
- **Absolute 1–5 judges for A/B decisions**: they agreed with the user's blind picks 2–3/12; they tie two
  good reports. The **pairwise judge** (both reports, both orders) agreed 9/12.
- **Unblinded taste**: the user's preference for the planner reversed when blinded (8–4 for the default).
- **Nicer presentation of an empty result** is still a failure to the user ("no answers for both").
  The fix has to bring back data (→ fetch phase).

## 5. How we measure (method to keep for the fetch phase)

- Hard suites with named checks verified against hand-built answers (`analyze/suite.py`, `suite_northwind.py`,
  wide variants); a train/holdout split; ≥3 runs per case; case-stratified bootstrap CIs (`12_holdout_compare.py`).
- **Read every failure before believing it**: about half the early "failures" were test bugs.
- Judge on the Claude login (no API credit); compare only within one judge tag. Pairwise for A/B, absolute for trends.
- **The user decides by blind A/B pages** (`15_pref_page.py`); the pairwise judge is the proxy when they can't.
- Every eval produces review HTML; one commit per experiment with `LEARNINGS.md`.

## 6. Open risks

- **Wall time**: ~4–5 min/run on OpenRouter Qwen is hidden reasoning. Untested levers: reasoning off/capped
  (a model-setting change: ask first), DeepSeek, self-hosted vLLM.
- **Suite size**: 30 cases on 2 sample databases (Chinook, Northwind). Real enterprise schemas, messier
  semantics and larger extracts are untested.
- **Sandbox**: the REPL's limits are in-process; production needs an isolated pod (no network, read-only FS,
  no credentials).
- **Observability**: Langfuse shows no model/cost on `llm_query` spans (needs a hook).
- **The answerability call is unreliable on Qwen** (planner); the analyst's own tips + validator are what hold.

## 7. Handover to the fetch phase (next session)

The analyze side already states what it needs from SQL (`analyze/CONTRACT.md`):
rows not aggregates · wide (`t.*`) · the row key · unique readable aliases · names next to ids ·
the question's filters · ISO dates.

What the fetch phase should study:
1. A text-to-SQL agent that follows the contract, with its own suite (correct rows, key present, filters
   right, no fan-out), measured the same way (holdout × 3, pass is hard, HTML review, blind picks).
2. **The feedback edge (IDEAS 7a):** when `answer_status != "answered"`, send `next_step` back to fetch once,
   re-fetch and re-analyze. That turns "no data for 2030" into "here is 2023, and why".
3. The end-to-end graph: question → fetch → analyze → (optional re-fetch) → report, and follow-ups that reuse data.

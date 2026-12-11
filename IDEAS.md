# Ideas log

One line per idea. Status: 💭 raw · 🧪 trying · ✅ works · 🪦 dead (say why).

## Seed ideas (from the paper's thesis: *harness = a language primitive*)
- 💭 **History-as-variable memory** — long-running personal agent that delegates to a fresh sub-invoke when context fills, passing history by reference (StuLife trick).
- 💭 **Meta-agent that tunes its solvers** — top agent batches tasks, reads solver trajectories, rewrites their prompts/tools (AppWorld trick) — apply to a real task set of ours.
- 💭 **Typed LLM functions as a library** — `def classify(x) -> Label: return invoke(ReturnType(Label), task=..., x=x)` — build a small toolkit of these.
- 💭 **Hook lab** — custom hooks: cost dashboard, code-veto sandbox policy, "reviewer" hook that critiques before return.
- 💭 **Replay-driven dev** — record a run with TrajectoryRecorder, replay it deterministically, iterate on prompts without paying twice.

Verified facts and results live in `LEARNINGS.md`.

## Next for the analyze agent
**Default analyze node (anchored 2026-12-11):** `analyst.analyze_default()` = variant v25 + `analyze/playbooks/pb_default.json` (meta v1 + insight-tables + status presentation) + `analyze/skills_default/`, on Qwen 3.8 Flash. **Analyze phase concluded: see `playground/RETROSPECTIVE_ANALYZE.md`. Next phase: fetch (SQL generation).**
- 💭 Harder cases: ambiguous questions, messy data (nulls, dupes), 100k+ rows, pivot requests, phase-1 SQL that's subtly wrong (agent should flag it).
- 💭 Pre-bind `pd`/`np` + a `metrics` helper object (canonical metric functions) and measure the drop in steps.
- 💭 Offline self-improvement: meta-agent (Sonnet) reads Qwen trajectories (`out/traj`), writes a playbook, and we re-run the eval to measure the gain.
- 💭 vLLM swap: `hosted_vllm/` route, same code.
- 🪦 2026-12-09 **JAZ vs pi comparison**: deferred. We decided JAZ fits phase 2 better: Python-native, DataFrame passed as a variable, typed output, recursion, allow-list sandbox. Revisit only if JAZ hits a wall (e.g. long chat sessions needing compaction).

## JAZ mastery roadmap (analyze agent)
1. 🧪 Harder eval set: `analyze/suite.py` (16 cases) + `03_hard_eval.py`
2. 💭 Production shape: `analyze()` as a service function; sandbox config; vLLM `hosted_vllm/` config; timeouts; Langfuse generation spans hook
3. ✅ Step efficiency round 1: tag-strip hook + allow return-after-print → −13% steps, −15% tokens, 48/48 (see LEARNINGS)
3b. 🪦 Round 2 (stdlib allow-list, date parsing, tips): no step gain (+0.10, CI [−0.60, +0.79]). The step floor is the agent's work plan, not errors → hand over to the improvement loop.
4. 💭 Memory: case memory object (past question → working code), searched in code by the agent
5. ✅ Improvement loop #1: Sonnet meta-agent playbook → holdout steps −57% (5.21 → 2.25), 24/24 (see LEARNINGS)
5b. ✅ Transfer test on Northwind: steps transfer (6.56 → 2.56), v1 over-dedupes without a row key → v1.1 fixes it: 36/36 NW, 48/48 Chinook
5e. ✅ Meta-loop v2 (both DBs, wide, depth objective): holdout depth +0.24 [CI +0.05,+0.45], redundant charts −0.36, steps flat, $0.72 meta. Next: follow-up keep-previous tip; round 2 seeded from v2 to grow the library.
## TODO (2026-12-10, user-set direction; baseline = Qwen 3.8 Flash + pb_default + variant v23)
6a. 💀 Web skill libraries: community skills are generic; QuickInsights/contribution/mix-rate cards (pb_web) = insight -0.10, dq +0.02 (noise), read in only 8-9 of 42 runs. Not adopted. Retry only by naming a card in the workflow. Also tried in planner v3 fixed: cards read (insight-checks 25/42) but insight -0.26, +524 s/run; they crowd out drivers/drill-downs.
6b. 🔬 Idea → plan → execute harness. v1: dq +0.12 (noise), 39/42. v2 (answerability lock, uncapped), same volume-aware judge: dq +0.00, +121 s/run. v3 (brainstorm-max, up to 4 reviews): dq -0.13, 38/42, 700 s/run, but the USER prefers its tables (more "why/which" insight tables) -> revived: judge gets an `insight` score; v3 fix = answer table keeps the ranking measure; 3-way holdout vs default and default + insight card (pb_insight). Result (+ins judge): insight card on the default = insight +0.24*, 42/42, no extra time (candidate default); planner v3 fixed = dq +0.20, findings +0.29, but 40/42 and +371 s/run.
   - 6b-1 an LLM call that proposes analysis ideas (tables/charts beyond the answer) from the question, the data profile and the skills, with a self-reflection loop (critique: relevant? explains the answer? redundant? feasible with these columns?)
   - 6b-2 an LLM call that consolidates and refines the ideas into a short, ordered task list for the JAZ agent (each task: output table/chart, columns, method, finding to state)
   - 6b-3 the JAZ agent works through the tasks in a loop (one task or a few per step; returns the AnalysisReport)
   Compare with the single-agent baseline on depth/findings (dq), pass, steps and wall time.
5l. 🔬 Analyst model: DeepSeek V4.1 Flash ~10x faster than Qwen, depth +0.19 pooled (not yet significant), more steps (KeyErrors); Amazon Ergo 1.0 no gain, 40/42, prose-as-code steps. Next: tune the playbook for DeepSeek with the meta loop (fast evals), x3 on all 28 cases.
5k. ✅ Meta-agent as a headless Claude Code session (append-only library, ledger, driver-owned measurement): disciplined and auditable, but holdout dq +0.06 (noise), same as the Opus LLM meta-agent. Next: more and harder cases per eval (power), then rerun the loop on the CLI judge. 💡 Also test Qwen reasoning off/capped for speed (model settings frozen for now).
5j. ✅ Judge on the Claude login (`judge_cli.py`, default): stabler (depth self-r 1.00) but +0.3 vs the API judge; never compare across judges.
5i. ✅ v2.2 (style in code + chart-forms card + chart lint + data profile in the prompt): NW steps 4.04→2.42, chart fit +0.2, depth flat. Next: depth-focused skill cards (driver decomposition, period-over-period, segment contrast) and a 'cleaning must be stated in warnings' check in the validator; the fetch agent following CONTRACT.md.
5h. ✅ v2.1 (56/56 ×2, depth ≈3.5–3.7, NW +1 step vs v1.1). Next: meta-loop round 2 from v2.1 with a step penalty; a `depth` knob (quick vs deep) per request. Was: v2.1: column-name robustness (KeyErrors on Table.Column) + "no proxy metric as the answer when the measure is missing"; then meta-loop round 2 seeded from v2.1
5e-old. Meta-loop v2: train on BOTH datasets so the meta-agent finds such overfits itself (no human patch)
5f. 💭 Fetch→analyze contract: every extract must select the row's unique key, with typed dates
5g. ✅ Wide extracts (`SELECT t.*`): same correctness, but depth doesn't rise on its own (3.23→3.33); the judge's missed opportunities are the new columns, so depth must come from the playbook and skills
5c. 💭 Harder suite: Qwen is near-ceiling on correctness; add cases where quality differs (report richness, tricky stats)
5d. ✅ Skills library (on-demand cards via `skills.read`, `analyze/playbook.py`) + meta-loop v2 objective = depth on wide data (`07_improve_v2.py`): let the meta-agent grow named data-science skill cards over several rounds (the user's direction)
6. 🧪 Follow-ups = same data, stateless node call with `previous` (covered in suite v2)
7. ✅ Status/next_step presentation for empty and unanswerable reports (v25): anchored as the default 2026-12-11; user blind 2-1-2, pairwise 7-4
7a. 💭 Self-healing graph edge: when answer_status != "answered", route next_step back to the SQL node once and re-analyze. To the user, empty is a failure however it is presented ("no answers for both"), so the fix has to bring back data

# Learnings

What we've verified by running things. Each entry gives a date and, where it helps, the file
that proves it. Newest facts win: edit or delete an entry that turns out wrong instead of adding a contradiction.

## Setup and environment
- Python 3.14.7 venv via `uv venv --python 3.14 .venv`, plus `uv pip install -e ".[tracing]" python-dotenv pandas`. (2026-12-09)
- The `MockLLM` smoke test returns the scripted value (`playground/00_smoke_mock.py`). (2026-12-09)
- Run scripts from the repo root as `.venv/bin/python playground/...`. Running `../.venv/bin/python` from inside `playground/` prints `sys.prefix` RuntimeWarnings. (2026-12-09)

## Models and providers
- `anthropic/claude-sonnet-5-5`: LiteLLM can price it (`can_report_cost=True`, 1M context), so `cost_budget` works. (2026-12-09)
- `openrouter/qwen/qwen3.8-flash`: not in LiteLLM's price map, so `can_report_cost=False` and `max_input_tokens=None`. A `cost_budget` is rejected before the first call, so use `calls_budget`. `ContextWindowWarning` stays disabled for it. (2026-12-09)
- OpenRouter still reports the **billed** cost per call, so `LLMResponse.cost_usd` is filled in afterwards even though nothing can price the call in advance. (2026-12-09)
- OpenRouter keys start with `sk-or-`, Anthropic keys with `sk-ant-`. A misplaced key fails with `AuthenticationError` naming the env var. (2026-12-09)
- For vLLM in production, use LiteLLM's `hosted_vllm/` route: same code, only the config changes. (Not tested yet.)

## Langfuse
- `LangfuseTracing` (needs the `[tracing]` extra) sends `invoke` / `llm_query` / `repl_exec` spans to Langfuse Cloud EU. (2026-12-09)
- `llm_query` spans arrive as generic spans, so Langfuse shows **no model name or cost** on them. Fixing that would need a custom hook that sets generation attributes.
- To read traces back, the v1 `GET /api/public/traces` endpoint returns **410** (removed 2026-11-16). Use `GET /api/public/v2/observations?fields=core,basic,usage` and group the rows by `traceId`.

## JAZ API behaviour (verified)
- `ReturnType(T)` binds only the classes named in the type itself. For a dataclass, that means `AnalysisReport` but **not** the classes in its fields (`list[Chart]`), and field types are **not enforced**. Qwen once defined its own `Chart`. Fix: pass nested classes as inputs (`Chart=Chart`) and check `isinstance` in `ValidateReturn`. (2026-12-09, `playground/analyze/analyst.py`)
- `ValidateReturn(fn, max_failures=n)`: whatever `fn` raises is shown to the agent, which fixes the value and returns again. A good place to enforce output contracts such as JSON-serializable charts. (2026-12-09)
- In a nested `ConfigOverride(repl=...)` inside `live()`'s `ConfigOverride(llm=...)`, each group is replaced independently: the LLM is kept and the REPL is swapped. (2026-12-09)
- Hook handlers are named `on_<span>_<stage>`, e.g. `on_llm_query_complete(event)`. `event.response` carries `prompt_tokens`, `completion_tokens` and `cost_usd`. Return `[]` for no effects. (2026-12-09, `Meter` in `02_analyze_eval.py`)
- `TrajectoryDirectoryRecorder(dir)` writes `overview.md` and `trace.md` for each invoke, with every step's code and output. Good for debugging and as input to a self-improvement step. (2026-12-09)
- The REPL rejects a `return` in the same step that printed output (`reject_finish_on_printed_output=True`), which costs one extra call. A common Qwen slip. (2026-12-09)
- Inputs show up in the prompt as their `str()`. A DataFrame shows pandas' truncated head and tail, which is enough for the agent to see the columns.

- `PythonREPL`'s `exec_timeout` uses `SIGALRM` (`repl/_exec_guards.py`), which only works on a process's main thread. Run cases in parallel with `ProcessPoolExecutor`, not threads. A worker process runs each task on its own main thread. (2026-12-09, `03_hard_eval.py`)
- To count code errors, use `on_repl_exec_complete(event)`: `event.exec_result` is `Continue(output, exception)` for a non-final step, and `exception` is not `None` when that step raised. (2026-12-09)

## Sandbox (`PythonREPL`): read from `src/jaz/repl/`
- Defaults deny everything: `allowed_imports=None` (no imports at all), with file reads and writes denied. The default attribute policy allows everything except dunders and frame-bearing attributes, so pandas methods work.
- `exec_timeout` (30 s by default) can be raised by the agent with a `# timeout:` comment unless `allow_timeout_pragma=False`. `exec_memory_limit` sets a per-step memory (RSS) ceiling.
- **It is enforced inside the Python process, not by the OS.** Allowing a module that can touch the filesystem (pandas → `read_csv`) removes enforcement of the read/write path rules. In production, run it inside an isolated pod: no internet access, read-only filesystem, no credentials in its environment.

## Analyze-phase agent (text-to-SQL phase 2)
- **Speed metric = steps (LLM calls), not wall time.** OpenRouter adds latency that production vLLM won't have.
- **Graph-node shape:** `analyze(question, sql, data, semantic, previous=None)` is stateless. A follow-up passes the earlier report as `previous` and gets the full updated report back. `warnings: list[str]` is the node's signal to the graph, e.g. "the data can't answer this; the fetch step must add X". (2026-12-09, `analyze/analyst.py`)
- Hard suite v2: `analyze/suite.py`, 16 cases in 7 categories (basic, trap, pivot, ambiguous, wrong_sql, unanswerable, messy, large, follow_up), scored by named checks. Each truth comes from aggregate SQL or pandas over the *clean* data. The checks were verified against hand-built correct answers before any model run.
- Design: inputs are `question`, `sql`, `data` (DataFrame from phase-1 SQL with only joins/where) and `semantic` (schema plus canonical metric definitions), plus `Chart`. The output is an `AnalysisReport` with the answer table, extra tables, Vega-Lite charts, a summary and assumptions. (`playground/analyze/`)
- Chinook eval, 5 cases, 2026-12-09. **Both models 5/5**, including the Invoice.Total double-count trap (the semantic context's "never sum Total over line rows" rule worked):
  | Model | Calls per case | Time per case | Cost per case |
  |---|---|---|---|
  | Qwen 3.8 Flash | ~9 | 44–123 s | ~$0.007 |
  | Sonnet 5.5 | ~4 | 13–29 s | ~$0.054 |
- Qwen's extra calls come from pandas slips (KeyError on column names, SyntaxError, a missing `import pandas`) plus the return-after-print rule. Each one is recovered, but costs a call. That makes them the main thing to target with a playbook or by pre-binding `pd`.
- Writing canonical metric definitions into the semantic context in plain text was enough to stop the double-counting. Metrics in code (a `metrics` tool) haven't been tried yet.
- Sample DB: Chinook v1.4.5 SQLite (`playground/data/chinook.sqlite`, 2009–2013). Phase-1 SQL is run read-only (`mode=ro`).

## Report rendering
- Blank Vega-Lite charts were caused by `"width": "container"` inside vega-embed's `div.vega-embed`, which is `display:inline-block` and so 0 px wide. The spec itself was valid. Fix with CSS `.vega-embed{width:100%}`. Verified by rendering all 15 specs in Node vega-lite and by headless-Chrome screenshots before and after. Specs can be checked offline with `vl.compile` + `vega.View(...).toSVG()`. (2026-12-09, `02_analyze_eval.py`)

## Pi agent SDK (from docs.pi.dev, 2026-12-09; not run yet)
- TypeScript/Node only (`@earendil-works/pi-coding-agent`, `createAgentSession()`). From Python, the only route is a subprocess: `pi --mode rpc` speaking JSONL.
- No sandbox: extensions and bash "run with your full system permissions". Gate tool calls via the `tool_call` hook (`block`), and isolate with a container yourself.
- Custom tools use TypeBox schemas. Built-ins (`read`/`bash`/`edit`/`write`/...) can be restricted (`noTools`, `setActiveTools`). There is no first-class typed final output: use a "submit result" tool with a schema.
- Strengths: rich hooks (`context`, `tool_call`, `tool_result`, `before_agent_start`), persisted JSONL sessions, automatic compaction, AGENTS.md / skills. No subagent API: nest a `createAgentSession()` inside a tool.
- OpenRouter is built in. vLLM via `models.json` / `pi.registerProvider` with `api: "openai-completions"`.

## Hard eval v1 results (Qwen, 16 cases × 2, 2026-12-09, `out/hard_qwen3.8-flash_20261209_175633.*`)
- **30/32 runs passed under the original checks, 32/32 after fixing two over-strict checks.** By inspection, both "failures" were honest: a `None` "Profit Margin" column labelled "Not computable", and an empty media-type table next to the exact SQL the fetch step must add. The check now looks for invented *numbers*, not column names.
- Every hard category passed: wrong SQL from the fetch step (year mismatch, playlist fan-out duplicates), unanswerable/empty data, messy labels with duplicates and "$" prices, 269k rows, pivots, ambiguous questions, follow-ups. The `warnings` field was used correctly each time.
- **Steps: mean 5.9, median 5, max 12** (2 = the ideal "inspect, then return"). Mean input tokens per case: ~36k.
- **Where the wasted steps go (wasted steps per run, by cause, 32 runs):**
  - 17× the REPL rule rejecting a `return` in a step that printed (`reject_finish_on_printed_output`).
  - 12× **Qwen leaking its native tool-call tags** (`</parameter>`, `<tool_call>`) into the code → `SyntaxError`. Fixable deterministically with a hook that strips them before execution.
  - ~6× pandas `KeyError` (wrong column names after reshaping) and 4× `NameError`.
- Variance is real: the same case ranged from 7 to 12 steps across reps (`yearly_trend_top_countries`). Always run `--repeat ≥2` before trusting a step-count change.

## Step-saving fixes (Qwen, 2026-12-09, `analyze/analyst.py` `Opts`/`VARIANTS`, `04_compare.py`)
- **Adopted (`both`, now the runner default): `StripToolTags` hook + `reject_finish_on_printed_output=False`.**
  | | Runs | Pass | Mean steps | p90 | Input tokens per run |
  |---|---|---|---|---|---|
  | baseline | 64 | 61/64 | 6.12 | 11 | 39.0k |
  | both | 48 | **48/48** | **5.31** | 10 | **33.0k** |

  Δ mean steps −0.82 (−13%), 95% bootstrap CI [−1.61, −0.05], stratified by case. Input tokens −15%. `SyntaxError` went from 32 to 0 and the return-after-print rejections from 25 to 0.
- Qwen leaks more markup than `</parameter>`/`<tool_call>`: also `<invoke>`/`</invoke>` and nested ```` ```python ```` fences. Strip them at **`REPLExecEnter` with `DeleteCode`** on the parsed code. Not with `ModifyLLMResponse` on the response: JAZ needs the response's outer fence to extract the code.
- `reject_finish_on_printed_output=False` alone was riskier. In one run (`messy` r1) the agent returned after 2 steps without reviewing its output, with a wrong answer. Together with the hook there were no failures in 48 runs, but watch this in larger evals.
- **Noise dominates small runs:** the same case swings 2↔12 steps between runs. Single ablations with n=32 could not be told apart. Use ≥3 runs per case and a case-stratified bootstrap.
- Can't pre-bind `pd`/`np` as inputs: input names can't be reassigned, so the agent's `import pandas as pd` would fail.
- Remaining errors (48 runs): `KeyError` ×7 (column names after reshaping), `.dt` on string dates ×2 (SQLite returns dates as text), forbidden imports ×4 (`re`, `collections`, `time`, `Chart`). Candidate fixes: widen the import allow-list with harmless stdlib modules, parse date columns before handing `data` over (a data-type contract between the fetch and analyze nodes), and a playbook for column-name errors.

## Step-saving round 2: a null result (Qwen, 2026-12-09, variant `r2`, 48 runs)
- `r2` = `both` + harmless stdlib allow-list (`re`, `collections`, `itertools`, ...) + parsing ISO date columns before handing over `data` + two tips (check column labels after a reshape; dates are already parsed).
- **No step gain:** 5.42 vs 5.31 mean steps. r2 − both = +0.10, 95% CI [−0.60, +0.79]. The default stays `both`.
- Errors just moved: `.dt`-on-text errors disappeared, but new ones appeared (`import typing`, and trying to `import Chart` / `AnalysisReport`, which are injected names, not modules). Errors are now only ~0.6–0.7 per run.
- **Key insight: the step floor is the agent's work plan, not its errors.** About 4.6 of ~5.3 steps are deliberate: inspect → compute → verify → build charts → return. Further cuts need a different plan (e.g. "inspect and compute in one step"), which is what a learned playbook / the improvement loop should discover.
- Date parsing still belongs in the **fetch→analyze data contract** (typed columns), whatever its effect on steps.

## Eval-suite lessons (2026-12-09)
- 4 of the 5 "failures" seen so far were **test bugs, not agent bugs**: column-name checks instead of value checks, a phrase regex too narrow ("no 2016 rows"), and twice synthetic large data the agent rightly saw through (120 identical blocks → flagged as duplicates; dates shifted outside the semantic period → filtered, with a warning). **Read every failure before believing it.**
- The agent treats `semantic.md` facts (the sales period) as rules and filters by them. That's good, but it means test data must respect them.
- Runs save `*.pkl` with the full reports, so checks can be re-scored without LLM calls (`PYTHONPATH=playground/analyze` to unpickle).

## Improvement loop #1: Sonnet meta-agent → playbook (2026-12-09, `05_improve.py`, `analyze/playbooks/pb_20261209_201048.md`)
- Setup:
  - The meta-agent is a JAZ `invoke` on Sonnet.
  - Inputs, all as variables: the baseline runs with their **full traces**, a baseline summary, the analyst's task text, an `evaluate(guidance, case_ids, repeat)` tool that runs the Qwen solver in worker processes on **train cases only**, and `evals_left()`.
  - It returns a typed `Playbook` (workflow, tips, skills, rationale). A validator rejects dataset-specific words and more than 4000 characters.
  - The suite is split into 8 train cases and 8 holdout cases.
- The meta-agent cost **$0.46** (11 iterations, 454k prompt tokens) and used 4 evaluate rounds (64 Qwen runs). Its own process: candidate 1 reached 2.12 steps but failed the messy case (dropped rows) → it added data-recovery tips → 16/16 passed at 2.69 steps on train.
- **Holdout result (8 unseen cases × 3 runs vs the `both` baseline):**
  | | Pass | Mean steps | Median | Max | Input tokens per run |
  |---|---|---|---|---|---|
  | baseline | 23/24 | 5.21 | 4.5 | 12 | 32.3k |
  | playbook | **24/24** | **2.25** | 2 | 5 | **14.2k** |

  Δ steps **−2.96 (−57%)**, 95% CI [−3.67, −2.25]. Cost per run unchanged (~$0.005): fewer, bigger steps.
- What did it: **work-plan batching** ("step 1 = one big inspect+compute cell, step 2 = build + return"), not error fixes. Errors per run were unchanged (0.50). This confirms the round-2 insight that the step floor was the plan.
- Trade-off: slightly leaner reports. Extra tables per report 2.83 → 2.04, summary 584 → 490 chars, warnings 2.83 → 2.00. Charts and assumptions unchanged, and all checks still passed. Watch for answers that are too thin.
- Caveats: the holdout uses the same database and the same test author, so transfer to *other* databases is untested. Some tips echo our semantic context (line-level revenue vs order totals). One tip ("never print and return in the same cell") contradicts our REPL config, harmlessly.
- Tool lesson: check the `evaluate` arguments *before* spending budget. The meta-agent first passed the `Playbook` object instead of text and burned one round. It also tried `pb.__dict__`, which the REPL blocks (no dunder attribute access).
- Usage: `.venv/bin/python playground/03_hard_eval.py --guidance playground/analyze/playbooks/pb_20261209_201048.md ...`

## Transfer test: Chinook-trained playbook on Northwind (2026-12-09, `analyze/suite_northwind.py`, `semantic_northwind.md`)
- Northwind (extended jpwhite3 build): 16k orders, 609k lines, 2012–2023. Mixed date formats (830 date-only, 15,452 with a time), 21 unshipped orders, rare discounts (mostly 2016–2018), ~37 lines per order. Download: `https://github.com/jpwhite3/northwind-SQLite3/raw/main/dist/northwind.db`.
- 12 cases in the same categories, with new traps: discount-adjusted net revenue, order-level `Freight` repeated over lines, `EmployeeTerritories` fan-out, mixed date formats, extracts of 2k–609k rows. Checks were verified against hand-built correct answers (naive freight and no-discount answers fail as intended).
- **Steps transfer fully:** baseline 6.56 → playbook 2.72 mean steps (Δ −3.83, 95% CI [−4.44, −3.22]), input tokens 46.0k → 18.7k. Cost per run slightly higher ($0.0058 → $0.0074): bigger cells, more output.
- **Correctness after fixing test bugs: baseline 34/36, playbook 33/36.**
  - Test bugs: an ambiguous "lately" question checked values instead of ranking (now `keys_present`; every run had the same top 3); a case-sensitive chart regex; a row-count limit that rejected "others" and total rows.
  - **Real negative transfer:** the playbook's "check full-row duplicates / drop exact duplicates" tip (learned on Chinook's injected duplicates) made the agent drop *legitimate* lines when the extract had no unique key (no `ProductID` selected): 3 of 36 runs, vs 1 of 36 in the baseline. Northwind's lines are unique on (OrderID, ProductID).
  - Baseline-only soft failure: a revenue column labelled "gross-profit proxy" under a profit question (numbers under a profit-named column).
- **Fix (playbook v1.1, `pb_20261209_201048_v1.1.md`):** "only de-duplicate on a unique row key; without one, identical rows can be real — keep them and ask the fetch step for the key". On the affected cases: Northwind 12/12 (after the row-count fix), and the Chinook cases that *need* de-duplication still 9/9. In one run the agent kept 658 look-alike rows, quantified the ~$366k at stake and asked for `od.ProductID`.
- Lessons:
  - A playbook learned on one dataset carries over its *process* (batching) but can overfit its *heuristics* (aggressive de-duplication). Validate every playbook on a second dataset before adopting it.
  - The fetch→analyze contract should require the row's unique key in every extract.
  - Again, 4 of 7 "failures" were test bugs: read every failure.
- **Final, all runs re-scored with the current checks (3 runs per case):**
  | Suite | Version | Pass | Mean steps | Max | Input tokens | $ per run |
  |---|---|---|---|---|---|---|
  | Northwind | baseline (`both`) | 34/36 | 6.56 | 15 | 46.0k | 0.0058 |
  | Northwind | playbook v1 | 33/36 | 2.72 | 6 | 18.7k | 0.0074 |
  | Northwind | **playbook v1.1** | **36/36** | **2.56** | 5 | 18.3k | 0.0056 |
  | Chinook (all 16) | **playbook v1.1** | **48/48** | **2.31** | 5 | 13.9k | 0.0053 |

  v1.1 is the recommended guidance: `--guidance playground/analyze/playbooks/pb_20261209_201048_v1.1.md`.
- Another over-strict check found: a status table with "rows with a media-type column = 0" counted as invented numbers. `no_column_like` now flags only non-zero numbers.

## Wide extracts + depth judge (2026-12-09, `analyze/wide.py`, `analyze/judge.py`, `06_judge.py`)
- `wide.py` widens each case's fetch SQL to every column of every joined table (aliased `Table.Column`, BLOBs skipped), the same questions and checks: suites `chinook_wide` / `northwind_wide`. 4→25 columns typical; the biggest NW extract is 609k rows × 27 columns, 574 MB in pandas, and still fine.
- Depth judge = Sonnet JAZ call returning `Judgement(depth 1–5, perspectives, redundant_charts, relevance, missed_opportunities)` from a text digest of the report (tables' heads, chart marks and encodings, summary). It costs about $0.01 per run. "The same data in another chart type" counts as redundant.
- **Wide columns alone do not deepen the analysis.** v1.1 playbook, 3 reps:
  - Chinook depth 3.23 → 3.33. Northwind depth 3.22 → 3.25. Redundant charts 1.17 → 1.21 and 0.97 → 1.14.
  - Charts per report stay about 2.5. Correctness stays 48/48 (after the fix below) and 36/36. Steps 2.31 → 2.58 and 2.56 → 2.36.
  - The judge's top "missed opportunities" on wide runs are exactly the new columns: billing country, hire date, shipper delay, discount, year-over-year. The analyst sees the columns but doesn't use them, because the playbook's "2–3 steps" plan stops at the question.
  - Files: `out/hard_*v1.1_{chinook,northwind}_wide_*.{pkl,judge.json}`, narrow `*.judge.json` alongside.
- **Test bug found by wide data:** `large()` mutated only the narrow columns, so the wide copies (`Invoice.InvoiceDate`, `InvoiceLine.InvoiceId`, `Invoice.Total`) still held the original values. Qwen correctly diagnosed a "120x fan-out" and reverted to the real rows (2/3 failed the check). Fixed by giving one date shift per synthetic invoice, mirroring the wide copies and recomputing `Invoice.Total`: 3/3. Lesson: synthetic data must stay consistent across *every* column the extract can carry.
- Wide out-of-scope follow-ups become partly answerable (ids like `MediaTypeId` / `SupplierID` are present), so their checks are overridden: keep the previous answer and name the gap.

## Meta-loop v2: skills library + depth objective (2026-12-10, `07_improve_v2.py`, `08_holdout_v2.py`, `analyze/playbook.py`)
- Setup:
  - The playbook has two parts. `workflow` + `tips` go in the prompt. A **skills library** of `SkillCard(when, body)` is given to the analyst as a `skills` object; its class docstring is the catalog, and the analyst calls `skills.read(name)` on demand.
  - Qwen reads the relevant cards by itself: 2 of 3 in a smoke run, and about 30 reads per card across 42 holdout runs.
  - The meta-agent (Sonnet) optimizes **depth** (the judge) under two constraints: correctness and about 3.5 steps or fewer.
  - It trains on 14 **wide** cases from both databases (Chinook + Northwind) and is held out on the other 14.
  - A validator blocks dataset terms, more than 4000 prompt characters, more than 12 cards, and cards over 1500 characters.
- The run took 4 evals and 11 meta steps. **Meta cost $0.72** (Sonnet), plus Qwen and judge calls in each eval.
  - Path: the first version had the most depth (4.14) but 4.0 steps from error-burning. Error-avoidance tips and reading cards inside the inspect cell brought it back to 2.64 steps.
  - Its new cards are `analysis-angles` (6 angle types: trend, segment, mix, drivers, distribution, drilldown) and `chart-no-redundancy` (no two charts share x-dimension + measure; ban bar + pie of the same groups).
  - Result: `analyze/playbooks/pb_v2_20261209_231428.json` + `skills_v2_*/`.
- **Holdout, 14 unseen wide cases × 3, seed vs learned:**
  - Depth 3.29 → **3.52** (Δ +0.24, 95% CI [+0.05, +0.45]).
  - Redundant charts 1.12 → **0.76** (Δ −0.36, CI [−0.74, 0.00]).
  - Perspectives 4.74 → 5.24. Steps 3.05 → 2.88 (CI includes 0). Pass 42/42 → 41/42.
  - File: `out/holdout_v2_20261210_003206/`.
- The one failure was real. In `nw_followup_out_of_scope_wide` (1/3) the follow-up rebuilt the answer table from raw data instead of keeping `previous.answer_table`, and the values drifted. Next tip candidate: "in follow-ups, reuse previous.answer_table unchanged".
- Ceiling cases: the empty or unanswerable cases stay at depth 1–1.3 whatever the playbook. That's right, and it lowers the means.

## v2 on the full wide suites + follow-up keep fix + a 7-hour hang (2026-12-10)
- **v2 on all 28 wide cases**, 1 run, vs v1.1 (3 runs):
  - Depth: Chinook 3.33 → 3.62, Northwind 3.25 → 3.83. Redundant charts about 1.2 → 0.57.
  - Pass 15/16 + 12/12.
  - **Risk: Northwind steps 2.36 → 4.67.** Five cases took 5–10 steps from repeated `KeyError`s on `Table.Column` names and some `SyntaxError`s. Bigger analysis cells give more chances to mistype a column name. The 3-run holdout average (steps flat) hid this.
  - **Risk: invented proxy.** On `unanswerable_margin_wide`, v2 put a "Margin Proxy: price premium over $0.99" into the answer table. The depth push tempts it to answer an unanswerable question with a stand-in metric. v1.1 did this 0 of 3 times.
  - Side-by-side page: `09_compare_html.py` → `out/compare_v11_vs_v2_wide.html`.
- **Follow-up keep fix** (variant `keep` = `both` + `Opts.keep_previous`):
  - Prompt: build on copies of `previous`. Validator guard: the previous answer table must appear unchanged (±0.01, names ignored) in the answer or extra tables, and no chart may be dropped.
  - Tested on 5 follow-up cases × narrow/wide × 3 runs, with v2: pass 30/30 vs 30/30, **steps 1.94 → 1.48 (−24%)**.
  - The original 1/3 failure didn't recur in either variant, so the guard's main measured effect is fewer steps. It is still kept as a cheap safety net.
  - Files: `out/hard_*_{both,keep}+pb_v2_*_*20261210_0[12]*`.
- **Hang:** one OpenRouter response stream stalled on an open SSL socket, and the eval sat idle for 7 h. LiteLLM sets no request timeout by default.
  - Found with `sample <pid>`: the main thread was in `_ssl__SSLSocket_read` → `poll`.
  - Fix: `lab.llm()` defaults to `timeout=180`. A timeout raises `APITimeoutError`, which JAZ's retry policy retries.

## v2.1: column-name normalization + no-proxy tip (2026-12-10, `analyze/playbooks/pb_v2.1.json`, variant `v21`)
- Variant `v21` = `both` + the `keep` follow-up guard + `normalize_columns`. Wide aliases `Table.Column` become `Column` when the bare name is unique (ambiguous ones like `Track.UnitPrice` stay qualified).
- Playbook tips added:
  - Copy column names from `data.columns`.
  - Rename only copies, at the end.
  - Pick one type for year labels.
  - Never put a proxy metric in the answer table when the asked measure is missing.
- **The analyst reads column names from the SQL text.** On the first v2.1 run, only the data was renamed, so the analyst copied `AS "Invoice.Total"` from `sql` and got KeyErrors: about 20 of 26. Fix: rewrite the quoted aliases in `sql` along with the data. KeyErrors per run fell 0.46 → 0.19 (Chinook) and 0.46 → 0.33 (Northwind). Production rule: normalize names in the fetch step (clean aliases), or change the SQL and the data together.
- Results, wide suites, 2 runs × 2 rounds:
  - **Pass 56/56 in both rounds** (v1.1 82/84, v2 27/28). The unanswerable margin case now returns an empty answer and a warning, with no proxy.
  - Depth: Chinook 3.53–3.72, Northwind 3.50–3.54 (v1.1: 3.33 / 3.25). Redundant charts 0.75–1.08 (v1.1 about 1.2).
  - Steps: Chinook 2.72–2.94, Northwind 3.29–4.04, against v1.1's 2.58 / 2.36. The v2 4.67 tail is mostly gone, but **depth costs about +1 step on Northwind**. Many high-step runs have no KeyErrors at all: they're longer cells with SyntaxErrors, or extra exploration.
  - Between-round variance on the same config is about ±0.4 steps per database. Two runs per case can't resolve differences under about 0.5 steps.
- Check-harness bug: `_tables` crashed on `reset_index` when the index name was also a column (Month as both). Fixed (`suite._flat`); the rescored run passes.
- Side-by-side page: `out/compare_v2_vs_v21_wide.html`. Files: `out/hard_*v21+pb_v2.1_{chinook,northwind}_wide_20261210_{094701,101047,103410,105748}.*`.

## v2.2: chart style in code, chart form as a skill, data profile in the prompt (2026-12-10, variant `v22`, `analyze/playbooks/pb_v2.2.json`)
- **Style is now in code, not in the prompt.** `analyze/theme.py` `apply_theme` removes whatever styling the agent wrote and applies one theme (dataviz reference palette in fixed order, one-hue sequential, hairline grid, 4px bar ends, 2px lines, tooltips, full width). Agent tokens go to form and content only. Preview: `out/theme_preview.html`.
- **Form is taught by the `chart-forms` card** (`analyze/skills_v22/`). Qwen reads it on its own. The judge's chart fit rose 3.56→3.78 (CK) and 3.42→3.62 (NW).
- **Chart lint in the validator** (dual axis, pie with >6 slices, >8 colors, one-bar chart, fields missing from the data) fired only 2× per suite, so its step cost is ~0. Offline on the 143 v2.1 charts it flagged 9.
- **A deterministic data profile in the prompt** (`analyze/dataprofile.py`: roles, row key, near-unique/fan-out keys, numbers stored as text, duplicate columns) is the big step win. NW steps went 4.04→**2.42** (p90 7→3, max 13→8), with prompt tokens 31k→19k. CK went 2.72→2.56. REPL errors went 19→6 (NW). Don't name the module `profile.py`: it shadows the stdlib module.
- Pass rate: 31/32 + 24/24 (v2.1 was 32/32 + 23/24). The one fail (`messy_genre_revenue_wide`) had a correct, de-duplicated answer, but the summary said "reconciled total" with no "duplicate" in warnings. That is a reporting miss, not an analysis one.
- **Depth is flat** (3.59→3.56 CK, 3.46→3.46 NW). Style and profile buy speed and chart quality, not depth. Depth still has to come from prompts and skills.
- The fetch→analyze contract is written down in `analyze/CONTRACT.md`.
- Files: `out/hard_qwen3.8-flash_v22+pb_v2.2_{chinook_wide_20261210_113046,northwind_wide_20261210_120450}.*`; side by side: `out/review_v21_vs_v22_wide.html`.

## Meta-loop v3: Opus meta-agent + judge v2 + Qwen task v3 (2026-12-10, `10_improve_v3.py`, `analyze/playbooks/pb_v3_20261210_131816.json`)
- **Judge v2** (`analyze/judge.py`): evidence first, then anchored depth 1-5 (a 4 needs an angle that EXPLAINS the answer with numbers) and a new `findings_quality` score. The prompt tells it that its scores train an optimizer, so padding is penalised. On 3 smoke reports it flagged re-cuts and an unused drivers table. Scores are not comparable with judge v1.
- **Task v3 for Qwen** (variant `v23` = v22 + `TASK_V3` + cleaning guard). Cleaning guard: when the profile sees duplicate copies, the warnings must mention them; it fires only on the 2 messy cases. Train baseline with pb_v2.2: 27/28, steps 2.82, depth 3.50, findings 3.68.
- **The Opus meta-agent was cheap and disciplined**: $2.27, 29 iterations, 90/168 runs. It returned its best *measured* candidate (v4b: 28/28, steps 3.07, depth 3.70, findings 3.78), not its last one. Later candidates v5/v6 were no better (3.70/3.56, 3.57/3.71).
- **But it rebuilt the library and silently dropped `analysis-angles`** (its reason: "options but no code, so drivers were rarely computed"). It replaced it with a fixed A/B/C recipe (drivers, change, contrast) in `explain-drivers`. The distribution/outlier and drill-down angles lost their home. Lesson: a meta-loop needs an append-only library (retire with a reason), not "edit or rebuild".
- Holdout (judge v2 on the API, 14 unseen cases x2, vs pb_v2.2 with the old task v22): depth +0.32 [+0.04,+0.61], findings +0.50 [+0.18,+0.82], but steps +0.39, prompt tokens +37%, and perspectives fell 4.37 -> 3.96. A later re-test against the new task (x3, next section) wipes out the depth/findings gain: it belonged to TASK_V3, not to the Opus playbook.

## Meta-agent changed: Opus LLM -> headless Claude Code session (2026-12-10, `11_meta_claude.py`, `playground/meta/`)
**Read results by meta-agent and by judge.** This experiment swapped the meta-agent, and right after it the judge, so numbers from different setups are not interchangeable:
| period | meta-agent | judge | which numbers |
|---|---|---|---|
| up to v2.2 | Sonnet LLM (`07_improve_v2.py`) | judge v1, API | all sections above "Meta-loop v3" |
| meta-loop v3 | **Opus LLM** via `invoke` (`10_improve_v3.py`) | judge v2, API | improve_v3_*, the first holdout |
| meta-loop v4 | **headless Claude Code** session of this repo (`11_meta_claude.py`) | judge v2, API | meta_claude_20261210_170947, holdout_v2_20261210_192921 / _200724 |
| from now on | (Claude Code) | **judge v2 on the Claude login** (`judge_cli.py`, default) | scores ~+0.3 higher: re-judge baselines, never mix |

- **Setup.** The driver owns measurement: validation, Qwen runs, judging, `ledger.jsonl`. The Claude Code session owns `playground/meta/`: it edits the playbook and skills, keeps `LEDGER.md` (evidence, hypothesis, change, expected, result per version) and commits each version, then answers each turn with structured output (`--json-schema`: evaluate | done). It is resumed with `--resume <session>`. Its brief is `playground/meta/BRIEF.md`. **The skills library is append-only**: the driver rejects a version where a card disappears without being moved to `skills/retired/` with a reason named in the ledger.
- **Behavior vs the Opus LLM meta-agent.** It is more careful. It retired `average-metric-drivers` with evidence (the card cost a pass) instead of dropping cards silently. It refused to revert an uncommitted human edit that the driver blamed on it. It found a driver bug (porcelain path parsing). It re-measured its leader (v1 -> v5) when noise was the bottleneck, and set a decision rule before seeing the result. But in the end the library did not grow: the one new card was retired.
- **Train results (judge v2, API, 28 runs each).** v0 27/28 depth 3.50 findings 3.68; v1 28/28 3.68/3.79 at 2.36 steps; **v1 re-measured (v5): 3.50/3.73 at 2.93 steps**. The same playbook moves ~0.2 in depth and ~0.6 in steps between two 28-run measurements, so every version difference was inside the noise. Final = v1 (`analyze/playbooks/pb_meta_20261210_170947.json`).
- **Holdout (14 unseen cases x3, judge v2 API, all on task v23; `12_holdout_compare.py`).** Primary metric dq = mean(depth, findings):
  - v0 (pb_v2.2): 42/42, dq 3.43, depth 3.29, findings 3.57, steps 2.19
  - Claude Code meta v1: 42/42, dq 3.49 (Δ +0.06 [-0.10, +0.23]), steps 2.29, redundant charts 0.67 vs 0.79
  - Claude Code meta v3 (exact eval3 playbook): **41/42** (fake profit on `nw_unanswerable_profit_wide`), dq +0.02, steps +0.40
  - Opus meta v3: 42/42, dq +0.06 [-0.13, +0.26], steps +0.57 [-0.02, +1.24]
  **No playbook change since v2.2 moves holdout depth or findings beyond noise once the base task is v3.** The gains this round came from TASK_V3 (findings +0.39 on holdout) and the data profile. Playbook-level depth has plateaued at this measurement precision (14 train cases x2 per evaluation cannot see 0.1). Next levers: more and harder cases per evaluation, a stronger analyst model, or a stabler judge.
- **Billing gotcha.** `lab.py` loads `.env` into `os.environ`. A `claude -p` child that inherits `ANTHROPIC_API_KEY` bills the **platform API key** instead of the Claude login (`apiKeySource: ANTHROPIC_API_KEY` in its stream-json init). Strip the key from the child env and it reports `none` (login). $24.48 of the session's $39.74 went to API credit before the fix. `--bare` does not read the login at all.
- **Driver lessons.** Commit human edits only while the session is idle (the driver blames any dirty file outside `playground/meta/` on the session). Save the pending evaluation (`state.to_measure`) before measuring so a restart does not re-prompt the session. Each session turn cost $1-8 (it re-reads repo context).

## Qwen latency is hidden reasoning; evaluation parallelism (2026-12-10)
- OpenRouter's dashboard "latency" (1-2 s) is time to first token. Qwen 3.8 Flash reasons by default: **~11.6k completion tokens per REPL step** on our prompts, at ~100 tok/s, so ~117 s per step and ~4.5 min per run (eval1 of meta_claude). A direct check: default 4.2 s / 324 reasoning tokens; `reasoning.effort=low` was *not* smaller (597); `reasoning.enabled=false` 1.0 s / 0. Model settings left unchanged on purpose (quality risk untested).
- Parallel analyst runs: 4 -> 14 -> **28** (`07_improve_v2.run_and_judge`, `03_hard_eval --workers`). Runs are independent processes, so results are unchanged. A full 28-run evaluation went from ~35-40 min to ~16 min (14 workers) and one wave at 28.

## Judge on the Claude login (2026-12-10, `analyze/judge_cli.py`, `13_judge_calibrate.py`)
- `judge.judge_many` now defaults to backend `cli`: headless `claude -p --model sonnet` with our own system prompt (judge v2 TASK + `Judgement` doc), only the StructuredOutput tool (`--tools ""`), `--setting-sources ""`, `--strict-mcp-config`, `--disable-slash-commands`, an empty cwd, and no `ANTHROPIC_API_KEY`. That means no API credit. `JAZ_JUDGE=api` restores the old judge. Each judgement carries `_judge` (`cli:sonnet` / `api:...`).
- **Calibration** on 30 holdout reports. CLI vs API: depth r 0.90 (70% exact, 100% within 1) but **+0.30 higher**; findings +0.33, r 0.31; relevance +0.23; redundant -0.17; chart fit +0.00 r 0.67. CLI vs itself (second pass): depth r 1.00 (identical), findings r 0.70, chart fit 0.77. So the CLI judge is **stabler but more lenient** and is a different judge: compare only within one judge, and re-judge any baseline before comparing.

## DeepSeek V4.1 Flash as the analyst (2026-12-10, `08_holdout_v2.py --model`, judge = Claude login)
- Holdout, 14 unseen cases x3, playbook meta v1 (`pb_meta_20261210_170947`), variant v23. Every number below comes from the CLI (Claude-login) judge; Qwen's saved reports were re-judged with `14_rejudge.py`. These are not comparable with the API-judge holdout numbers above.
  - Qwen 3.8 Flash: 42/42, dq 3.67, depth 3.52, findings 3.81, steps 2.29, **292 s/run**
  - DeepSeek V4.1 Flash: 42/42, dq 3.88, **depth 3.79 (Δ +0.26 [+0.05, +0.50])**, findings 3.98 (+0.17, CI spans 0), perspectives 4.6, relevance 4.29, steps 3.57 (+1.29), **30 s/run (~10x faster)**
  - With the CLI judge, Qwen v0 vs meta v1 is again a tie (dq +0.00).
  - **Replicate (DeepSeek again, with the DSML strip fix, `out/holdout_v2_20261210_204329`):** 41/42 (`followup_add_table_wide`: orders table missing), depth 3.64 (Δ +0.12 [-0.10, +0.33]), findings 3.86, dq +0.08 (noise), steps 3.17 (+0.88), 28 s/run. **Pooled over both DeepSeek batches (84 runs): depth 3.71 vs Qwen 3.52, findings 3.92 vs 3.81.** The first +0.26 was partly luck. DeepSeek likely deepens the analysis a little (about +0.2 depth) and is about 10x faster in wall time, but it is not yet a proven depth win, and it takes more steps.
- DeepSeek reasons ~5k completion tokens per run (Qwen ~26k), hence the speed. Its extra steps are mostly **leaked DSML tool markup** (`</｜｜DSML｜｜ parameter>`, fullwidth U+FF5C): 30 of 36 SyntaxErrors. `StripToolTags.JUNK_LINE` now also matches the DSML prefix (99/99 leaked lines in the traces match; real code containing ｜ is kept). In the rerun SyntaxErrors fell 36 -> 6 and steps 3.57 -> 3.17. KeyErrors are now the main waste (12 in 42 runs).
- Files: `out/holdout_v2_20261210_203706/`, `out/review_holdout_qwen_vs_deepseek.html`.

## Amazon Ergo 1.0 as the analyst (2026-12-10, `openrouter/amazon/ergo-1.0`, judge = Claude login)
- Holdout x3, meta v1 playbook, variant v23 (`out/holdout_v2_20261210_205701`, `out/review_holdout_qwen_vs_ergo.html`), compared with the CLI-re-judged Qwen reports:
  **40/42** (2 runs hit the 20-iteration limit: `yearly_trend_top_countries_wide`, `large_country_revenue_wide`), dq 3.64 (Δ -0.02 [-0.30, +0.19]), depth 3.50, findings 3.79, steps **4.48** (+2.19), **71 s/run** (Qwen 292, DeepSeek ~30). Redundant charts 0.45, chart fit 4.0.
- Ergo's wasted steps: it often answers in **prose instead of code** ("I'll confirm the revenue metric ..."). JAZ executes that as Python, giving SyntaxError on `’` (30) or `\` (14): 56 SyntaxErrors in 42 runs. The fix is not a tag strip; it needs a harness or prompt rule ("every reply is one code cell"), or a hook that rejects a prose-only reply with a short reminder.
- Verdict: no depth gain over Qwen, less reliable than both Qwen and DeepSeek. Not adopted. Opus as the analyst was not run (the user dropped it).

## Anchored default (2026-12-10)
- Decision (user): **Qwen 3.8 Flash + the Claude Code meta v1 playbook** is the default, chosen for cost. `analyze/playbooks/pb_default.json` (+ `analyze/skills_default/`, which keeps the retired card under `retired/`), `playbook.load_default()`, `analyst.analyze_default()` (variant v23). `03_hard_eval.py` defaults to `--variant v23 --playbook pb_default.json` (`--playbook none` for no playbook). The meta-loop seeds (`10_`, `11_`) default to it too.

## Harness 6b: idea -> reflect -> plan -> execute (2026-12-10, `analyze/planner.py`, variant v24, `pb_planner.json`; judge = Claude login)
- Holdout x3, Qwen. vs the default (meta v1, v23): **39/42**, dq 3.79 (Δ +0.12 [-0.07, +0.35]), depth +0.12 [-0.05, +0.31], findings +0.12 [-0.17, +0.45], steps 4.02 (Δ +1.74*), **474 s/run (+182*)**, redundant charts 0.50. Quality points the right way but stays inside noise. Costs and failures are real. Not adopted.
- **A confident plan overrides the analyst's safety tips.** On `nw_unanswerable_profit_wide` (no cost column) the planner planned "Gross profit by supplier" plus profit drivers, and the analyst built ProxyGrossProfit tables (2 of 3 runs fail `no_fake_profit`). The plan prompt's "check what the data covers" rule was not enough for Qwen. Next: a required `answerable/missing` field at the top of the plan JSON that locks task 1 to "warn".
- Planner cost on Qwen: 3.5 calls, 265 s per run (each call ~3k prompt + 6-10k reasoning tokens). The reflect loop now stops when a round drops and adds nothing. REPL steps median 2.5 but p90 8 and max 12: 4-6 tasks overload the build cell. Next: cap at 4 tasks, one reflect round.
- Files: `out/holdout_v2_20261210_213043/`, `out/review_holdout_default_vs_planner.html` (it shows each run's plan).

### Planner v2 + volume-aware judge (2026-12-10, `analyze/planner.py`, `analyze/judge_cli.py`, `analyze/judge_reference.json`)
- **Judge changed again:** the CLI judge now also sees, per question, the report's extra-table and chart counts next to the DEFAULT harness's average on that question (`judge_reference.json`, from the default's holdout pickles), with "volume earns nothing by itself". Tag `cli:sonnet+volref`. Scores are not comparable with plain `cli:sonnet`: the default re-judged with it scores dq 3.71 (depth 3.64, findings 3.79), against 3.67 before.
- Planner v2 = required answerable/missing field + a code lock (task 1 becomes "warn", other tasks "Context:"), 1 reflect round, no counts in prompts, no caps in code.
- Holdout x3, both sides judged `+volref`: **40/42**, dq 3.71 (Δ +0.00 [-0.29, +0.26]), depth -0.12 [-0.43, +0.17], findings +0.12 [-0.21, +0.43], steps 3.52 (Δ +1.24*), 412 s/run (+121*). The v1 gain (+0.12 dq) disappears once volume is calibrated. **Planner: dead on Qwen at this cost.**
- The lock fixed fake profit (3/3 pass on `nw_unanswerable_profit_wide`), but the answerable field itself is unreliable: yes / no / partly across the 3 reps. In the "yes" rep the analyst's own tip still caught it. Failures: 1 top-5 miss, and 1 run hit the iteration limit (20) on `nw_ambiguous_best_products_wide` with a 7-task plan.
- Uncapped, the planner made fewer outputs than the default (2.37 extra tables and 1.56 charts against 2.93 and 2.14), so volume did not cause the v1 gain. Planner cost: 218 s per run.
- Files: `out/holdout_v2_20261210_220016/`, `out/rejudge_volref_default/`, `out/review_holdout_default_vs_planner_v2.html`.

### Planner v3: brainstorm as many ideas as possible, up to 4 review rounds (2026-12-10, `analyze/planner.py` dafdc8a)
- Holdout x3, both sides judged `cli:sonnet+volref`: **38/42**, dq 3.58 (Δ -0.13 [-0.37, +0.08]), depth -0.14, findings -0.12, steps 3.17 (+0.88), **700 s/run (+408*)**. Worse than v2 and slower. More ideas do not mean more depth.
- Each run kept 11.2 ideas after review and made 4.1 tasks (max 7). Review rounds used: 2 in 21 runs, 3 in 14, 4 in 6; the early stop ends the loop once a round drops and adds nothing. The planner alone takes 514 s per run.
- **Correction (same day): it was not fan-out.** `yearly_trend_top_countries_wide` has one row per invoice, so nothing was double counted. The `top5` check needs each country's total revenue (the ranking measure) in some table. All 3 planner answer tables showed only the per-year columns and a grew flag; the default kept a total column. Fix: the plan's task 1 must show the measure used to rank, filter or sort. Lesson: read the check before diagnosing a failure.
- Files: `out/holdout_v2_20261210_222332/`, `out/review_holdout_default_vs_planner_v3.html`.

## Insight: judge score, insight card, fixed planner (2026-12-10/11, `analyze/judge.py`, `pb_insight.json`, `analyze/planner.py`)
- **Judge changed again:** a new `insight` score (1-5): what the user learns that the answer table does not show; 4 = a table tests competing explanations and says which wins. Tag `cli:sonnet+ins+volref`. All rows below were judged with it: the default and the old v3 were re-judged into `out/rejudge_ins/`.
- Holdout x3, Qwen:

| config | pass | dq | depth | find | insight | steps | s/run |
|---|---|---|---|---|---|---|---|
| default (meta v1, v23) | 42/42 | 3.64 | 3.52 | 3.76 | 3.52 | 2.29 | 292 |
| **default + insight card** (pb_insight) | **42/42** | 3.77 | 3.69 | 3.86 | **3.76** | 2.31 | 253 |
| planner v3 fixed (v24) | 40/42 | **3.85** | 3.64 | **4.05** | 3.64 | 3.31 | 663 |
| planner v3 old (re-judged) | 38/42 | 3.58 | 3.48 | 3.69 | 3.40 | 3.17 | 700 |

- **The insight card is the first prompt change with a significant quality gain at zero cost:** insight +0.24 [+0.02, +0.45]*, dq +0.13 [-0.06, +0.35], depth +0.17 [-0.02, +0.36], steps +0.02, time -39 s (noise), 42/42. 82% of its extra-table titles state a conclusion (default 37%), and 33% compare explanations ("X wins on volume, not price") against 22%. The card is generic, with no dataset words: a "why/which" question per table, competing explanations side by side, what the total hides, and the conclusion as the title.
- Planner v3 fixed: dq +0.20 [-0.01, +0.43], findings +0.29 [+0.00, +0.62], insight +0.12 (noise), steps +1.02*, **+371 s/run***, 40/42. Failures: 1 top5 (one rep still drops the total) and 1 fake profit (the answerability lock missed it). The best findings, but at more than 2x the latency.
- **The judge disagrees with the user on old v3:** the user preferred its tables, but it scores insight 3.40, below the default (3.52). The fixed v3 scores 3.64 and the insight card 3.76. Treat insight scores as a guide, and keep reading the HTML.
- Files: `out/holdout_v2_20261210_231751/`, `out/rejudge_ins/`, `out/review_holdout_3way_insight.html`.
- **Anchored (2026-12-11):** `pb_default.json` (with `skills_default/`) is now meta v1 + `insight-tables`, so `analyze_default()` and 03's default use it. The old default is kept as `pb_default_meta_v1.json`. Note: `judge_reference.json` (the volume reference) still comes from the meta v1 holdout runs, so the judge's reference counts are the old default's. The anchored guidance is 4159 characters, above the meta loops' 4000-character validator (`10_improve_v3.py`, `meta/BRIEF.md`): it was kept exactly as tested, so raise the limit or trim before seeding a meta loop from it.

## 6a: skill cards from web research (2026-12-11, `analyze/playbooks/pb_web.json`)
- **Sources:**
  - Community analysis skills (pandas-pro, data-analyst, exploring-data, data-analytics-reporter) are generic pandas/SQL how-to and teach almost nothing about finding insights. Only "unchecked gaps are directional" and "check completeness first" were new.
  - Useful method sources: Microsoft QuickInsights' 12 insight types with significance tests, BigQuery contribution analysis (rank segments by share of the change), and mix-vs-rate decomposition.
- **Built 2 generic cards** on top of the anchored default, with no dataset words:
  - `insight-checks`: outstanding #1 / near tie, top-2 share, laggard, evenness, share shift, change point, robust outlier, cross-measure correlation, plus honest wording.
  - `change-attribution`: contribution-to-change table, mix vs rate split, partial last period check.
- **Holdout x3, judge `cli:sonnet+ins+volref`, vs the anchored default:** 42/42, dq +0.02 [-0.21, +0.24], insight -0.10 [-0.33, +0.14], findings +0.07, steps +0.36 (noise). **No gain; not adopted.**
- **The agent rarely reads optional cards:** insight-checks was read in 8 of 42 runs, change-attribution in 9 (insight-tables, named in the workflow, in 34). Runs that read them score insight 4.00, against 4.09 for the baseline on the same cases, so even when read they add nothing measurable. To test a card fairly, name it in the workflow; the catalog alone does not get it read.
- Files: `out/holdout_v2_20261211_001547/`, `out/review_holdout_default_vs_webcards.html`.

### Planner v3 fixed + web cards (2026-12-11, `pb_planner_web.json`, variant v24)
- The planner's guide now has 5 cards (angles, insight-tables, insight-checks, change-attribution, chart-forms) and 3 new angles (explanations, checks, attribution). The executor workflow names when to read the cards.
- Holdout x3, judge `cli:sonnet+ins+volref`, vs the anchored default: 41/42, dq 3.65 (Δ -0.12 [-0.36, +0.12]), depth -0.17, **insight 3.50 (Δ -0.26 [-0.57, +0.05])**, steps +0.52, **777 s/run (+524*)**, redundant charts -0.40*. It is also worse than planner v3 fixed without the cards (dq 3.85, insight 3.64). 1 fake-profit failure: the answerability lock missed it again.
- **The cards were used, but insight fell.** Reads: insight-tables 34, insight-checks 25, change-attribution 14. Idea angles used the new menu: checks 62, explanations 58, attribution 40. Ideas 12.1, tasks 4.5, extra tables 3.17. Classic angles were crowded out: drivers 113 -> 81, drilldown 56 -> 31. The executor read duplicates-and-row-keys in only 8 runs, against 26 before. Mechanical tests ("evenness", "change point") produce findings that look like insights but explain less than drivers and drill-downs do.
- Conclusion: more methods in the prompt do not give Qwen more insight. The best config stays the anchored default (meta v1 + insight-tables): fastest, 42/42, highest insight.
- Files: `out/holdout_v2_20261211_003141/`, `out/review_holdout_planner_webcards.html`.

## Judge calibration against the user's blind picks (2026-12-11, `15_pref_page.py`, `16_judge_agreement.py`, `analyze/judge_pair.py`, `17_pairwise_agreement.py`)
- **Blind A/B** (holdout rep 0, sides shuffled, no names or scores): the user preferred the default (meta v1 + insight) over planner v3 fixed + web cards **8-4, with 2 ties**. Their earlier unblinded preference for the planner did not survive blinding. Picks are saved in `analyze/prefs/prefs_default_vs_planner_web_rep0.json`.
- **Absolute 1-5 judges cannot separate two good reports:** agreement on the 12 decisive picks was 2/12 (insight, `ins` and `ins2`) and 3/12 (dq). Both reports got the same integer score on 7-8 of 12. Weighting tables more (`ins2`) did not help, because it is a resolution problem, not a direction problem.
- **The pairwise judge agrees 9/12** (1 judge tie, 2 misses). It sees both reports, runs both side orders, and keeps a winner only when both orders agree (`cli:sonnet+pair1`, Claude login). Over all 3 reps: default 28, planner+web 12, tie 2.
- **Use pairwise for A/B decisions between configs.** Keep the absolute scores for trends and diagnostics.
- The user calls empty-data reports "failed, no answer" even though warning is the correct behaviour there: a presentation problem to look at.

## Presentation of empty and unanswerable reports (2026-12-11, variant v25, `pb_present.json`, `analyze/render_bits.py`)
- **Contract:** `answer_status` (answered / partial / no_data / not_answerable) and `next_step` (one concrete fetch fix plus the closest answerable question). A validator enforces both when the answer is empty. 0-row tables are dropped in code. Pages show a status banner instead of "Empty DataFrame". The old workflow line "a table of rows per year actually present" was what produced the empty tables on empty data.
- **Holdout x3:** 42/42, steps 2.74 (+0.43, noise), 237 s/run. Status labels were right on 12 of the 15 target runs and gave no false alarms on the other 27. The miss: `followup_out_of_scope_wide` was labelled "answered" 3/3 although the follow-up could not be added; that should be "partial". A next_step example: "Change the date filter to a period present... Closest question this data CAN answer: 'What was net revenue by country in 2023?'".
- **Pairwise (cli:sonnet+pair1), vs the default:** present wins 20, default 16, tie 6. On the 5 empty/unanswerable cases x 3: present 7, default 4, tie 4. On the other cases about even (13-12). Absolute scores: dq -0.13 [-0.37, +0.10] (noise; absolute scores do not resolve this, see the calibration entry).
- Files: `out/holdout_v2_20261211_015450/`, `out/prefs/pair_default_vs_present.pairwise.json`, `out/review_holdout_default_vs_present.html`, blind page `out/pref_default_vs_present.html`.
- **User blind picks (5 target cases, rep 0):** present 2 (`nw_unanswerable_profit`, `nw_followup_out_of_scope`), default 1 (`followup_out_of_scope`, where the present run showed media type IDs instead of names), ties 2 (both empty-result cases). The user's reason on the ties: "there are no answers for both". **On a truly empty extract a nicer failure is still a failure to the user; presentation only matters where some analysis is possible.** Pairwise judge vs these picks: 3/5; both misses are tie vs a slight win. File: `analyze/prefs/prefs_default_vs_present_rep0.json`.
- **Follow-up fix:** one general workflow line ("if what is asked cannot be added (a column, join or period it needs is missing), set answer_status = "partial" and next_step"). The two out-of-scope follow-ups x3 are now "partial" in 5/6 runs (was 3/6, and 0/3 on chinook), 6/6 pass. Files: `out/hard_qwen3.8-flash_v25+pb_present_{chinook,northwind}_wide_20261211_115000.*`.
- **Anchored as the default (2026-12-11):** `DEFAULT_VARIANT = "v25"`, and `pb_default.json` is now pb_present with the fix. The previous default is kept as `pb_default_insight_v1.json` (use it with v23).

## Analyze phase concluded (2026-12-11)
- Decision, alternatives, risks and the handover to the fetch phase: `playground/RETROSPECTIVE_ANALYZE.md`. Default = Qwen 3.8 Flash + v25 + `pb_default.json` + `skills_default/`. First alternative: DeepSeek V4.1 Flash (~10x faster wall time).

# JAZ — exploration lab

We're here to **discover, poke, and invent** with JAZ, not to maintain it. Bias to action:
try the thing, see what breaks, write down what we learned. Small experiments beat long plans.

## What JAZ is (one breath)
`invoke(...)` is a function whose body an LLM writes at runtime. The agent lives in a Python
REPL, every input (task, data, tools, its own history) is a *variable* it can touch, and it can
call `invoke` recursively. Paper: "Harness as a Language" (arXiv 2609.26891). The thesis is that
memory and self-improvement come from prompting plus this primitive, with no special harness.

## Ground rules
- **This repo is a generated release mirror.** Don't edit `src/jaz/`; to learn, read it. Our work goes in `playground/`.
- **Git: our work lives on the `lab` branch.** `main` mirrors upstream releases, so never commit to it. `.git/info/exclude` keeps out `.venv/`, `.env`, `playground/out/` (runs, traces, reports) and `playground/data/*.sqlite` (download command in `playground/data/README.md`). Never print, log or commit `.env` values.
- Python **3.14** venv at `.venv` (editable install + `[tracing]` + `python-dotenv` + `pandas`). Run from the repo root: `.venv/bin/python playground/NN_x.py`.
- **Programmatic only.** We use JAZ as a library from Python scripts, not the `jaz` console.

## Real LLM calls (the default for experiments)
Keys live in `.env` (`ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, `LANGFUSE_*`); `playground/lab.py` loads it.
| Name in `lab.py` | LiteLLM route | Use for | Budget |
|---|---|---|---|
| `QWEN` (default) | `openrouter/qwen/qwen3.8-flash` | cheap, fast iteration; sub-agents and workers | `calls_budget` only: LiteLLM can't price it, so a `cost_budget` is rejected |
| `SONNET` | `anthropic/claude-sonnet-5-5` | hard reasoning, meta-agents, final runs | `cost_budget` (USD) + `calls_budget` |

```python
from lab import *                                # .env, invoke, hooks, SONNET/QWEN, live()
with live(QWEN, max_calls=20):                   # LLM + BudgetPool + IterationLimit + LangfuseTracing
    out = invoke(ReturnType(list), task="...", items=data)
with live(SONNET, max_cost=0.50): ...            # bump limits only when the experiment needs it
```
- Every real run goes through `live()`, so it is always budgeted and traced. Check traces in Langfuse Cloud (EU). To read them in code, use `GET /api/public/v2/observations` and group rows by `traceId`. The v1 `/api/public/traces` endpoint returns 410 (removed 2026-11-16).
- Develop on `QWEN`, and switch to `SONNET` when Qwen's quality is the bottleneck. Comparing both is itself a good experiment.
- Use `MockLLM` only for pure plumbing tests (hooks, effects) where an LLM adds nothing.

## Cheat sheet
```python
from jaz import invoke, scope, configure, ConfigOverride
from jaz.hooks import ReturnType, BudgetPool, IterationLimit, RecursionLimit, FileLogger, TrajectoryRecorder
from jaz.llm import LiteLLM, MockLLM
invoke(ReturnType(int), task="...", data=x, tool=fn)   # inputs are keyword-only; positionals = hooks
invoke(task=t"Analyze {data}")                         # t-strings (3.14)
with scope(tool=fn): ...                               # dynamic scoping → nested invokes inherit
```
Where to read: `_agent.py` (the loop) · `_invoke.py` · `hooks/` (events/effects, `_builtin/`) ·
`llm/` (backends) · `templates/` (the prompts the agent actually sees) · `README.md` · `CHANGELOG.md`.

## How we work
- Experiments: `playground/NN_short_name.py`, each starting with `from lab import *` and runnable from the repo root. Note the result, model, calls and cost in a top comment.
- Ideas go in `IDEAS.md` (one line each, with a status emoji). Kill dead ideas loudly and say why.
- **`LEARNINGS.md` is our knowledge base.** Read it before starting an experiment, so we don't rediscover a gotcha. Update it at the end of every experiment, in its topic section, with a date and the file that proves it. Fix or delete an entry that turns out wrong. It holds facts we verified; ideas and plans stay in `IDEAS.md`.
- **Commit with every `LEARNINGS.md` addition.** When an experiment ends, update `LEARNINGS.md` (and `IDEAS.md`), then commit the code and those notes together on `lab`, in one commit per experiment. Subject `<area>: <what we learned>` (e.g. `analyze: tag-strip hook cuts steps 13%`), and a body with the key numbers and the result file names. Check the staged files for secrets first. Don't push unless asked.
- Push back on boring ideas and propose wilder ones. Ask "what would this look like as an `invoke`?"

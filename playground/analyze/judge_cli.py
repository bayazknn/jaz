"""Depth judge on the user's Claude login (headless `claude -p`), instead of the platform API key.

Same rubric (judge.TASK + the Judgement docstring), same digest, same output dict as judge.judge_run.
Isolation: our own system prompt, no tools but structured output, no settings/MCP/skills, an empty
working directory (no CLAUDE.md), and ANTHROPIC_API_KEY removed from the environment so Claude Code
authenticates with the login (verified: apiKeySource "none").
Calls are subprocesses, so a thread pool parallelizes them.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields

from judge import TASK, Judgement, columns_of, digest

SCHEMA = {
    "type": "object",
    "properties": {
        "evidence": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 8},
        "depth": {"type": "integer", "minimum": 1, "maximum": 5},
        "perspectives": {"type": "array", "items": {"type": "string"}},
        "redundant_charts": {"type": "integer", "minimum": 0},
        "relevance": {"type": "integer", "minimum": 1, "maximum": 5},
        "findings_quality": {"type": "integer", "minimum": 1, "maximum": 5},
        "missed_opportunities": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
        "chart_fit": {"type": "integer", "minimum": 1, "maximum": 5},
    },
    "required": [f.name for f in fields(Judgement)],
}
assert set(SCHEMA["properties"]) == {f.name for f in fields(Judgement)}, "schema out of sync with Judgement"

SYSTEM = (TASK.replace("Return a `Judgement` right away. You need no code beyond constructing it.",
                       "Reply only through the structured output, filling `evidence` first.")
          + "\n\nScoring schema (`Judgement`):\n" + (Judgement.__doc__ or ""))
_CWD = tempfile.mkdtemp(prefix="jaz_judge_")
_ENV = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}


def judge_run_cli(run: dict, columns: list[str], model: str = "sonnet", effort: str | None = None,
                  retries: int = 2, timeout: int = 300) -> dict:
    rep = run["report"]
    if rep is None:
        return {"id": run["id"], "rep": run["rep"], "error": "no report"}
    user = (f"question: {run.get('question', '')}\n\navailable_columns: {columns}\n\n"
            f"report (digest):\n{digest(rep)}")
    cmd = ["claude", "-p", "--model", model, "--no-session-persistence", "--output-format", "json",
           "--system-prompt", SYSTEM, "--tools", "", "--setting-sources", "", "--strict-mcp-config",
           "--disable-slash-commands", "--json-schema", json.dumps(SCHEMA)]
    if effort:
        cmd += ["--effort", effort]
    err = ""
    for _ in range(retries + 1):
        try:
            p = subprocess.run(cmd + ["--", user], cwd=_CWD, env=_ENV, capture_output=True, text=True, timeout=timeout)
            res = json.loads(p.stdout)
            so = res.get("structured_output")
            if so and not res.get("is_error"):
                return {"id": run["id"], "rep": run["rep"], **{f.name: so.get(f.name) for f in fields(Judgement)},
                        "_judge": f"cli:{model}", "_secs": round(res.get("duration_ms", 0) / 1000, 1)}
            err = str(res.get("result"))[:300]
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"[:300]
    return {"id": run["id"], "rep": run["rep"], "error": err}


def judge_many_cli(runs: list[dict], model: str = "sonnet", workers: int = 6, effort: str | None = None) -> list[dict]:
    from evalcore import ALL_CASES
    cases = {c.id: c for c in ALL_CASES}
    for r in runs:
        r.setdefault("question", cases[r["id"]].question)
    cols = {cid: columns_of(cases[cid]) for cid in {r["id"] for r in runs}}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda r: judge_run_cli(r, cols[r["id"]], model, effort), runs))

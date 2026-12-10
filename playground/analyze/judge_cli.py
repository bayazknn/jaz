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
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields

from judge import JUDGE_VERSION, TASK, Judgement, columns_of, digest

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
        "insight": {"type": "integer", "minimum": 1, "maximum": 5},
    },
    "required": [f.name for f in fields(Judgement)],
}
assert set(SCHEMA["properties"]) == {f.name for f in fields(Judgement)}, "schema out of sync with Judgement"

SYSTEM = (TASK.replace("Return a `Judgement` right away. You need no code beyond constructing it.",
                       "Reply only through the structured output, filling `evidence` first.")
          + "\n\nScoring schema (`Judgement`):\n" + (Judgement.__doc__ or ""))
_CWD = tempfile.mkdtemp(prefix="jaz_judge_")

# Output-volume reference (2026-12-10, user request): per question, the anchored DEFAULT harness's average
# number of extra tables and charts. The judge sees it next to the report's own counts, so a harness
# that simply produces more outputs is not rewarded for volume. Built by build_reference(); used only
# when the file exists and has the case. Judgements made with it are tagged "+volref": compare only
# runs judged the same way (re-judge the baseline too).
REFERENCE_PATH = Path(__file__).parent / "judge_reference.json"
VOLUME_NOTE = (
    "OUTPUT VOLUME (for calibration, not a score by itself):\n"
    "- this report: {tables} extra tables, {charts} charts\n"
    "- the reference system on this same question: {ref_tables:.1f} extra tables, {ref_charts:.1f} charts on average\n"
    "Judge depth by what the outputs EXPLAIN, not by how many there are. An extra table that answers its own "
    "question (a stated conclusion and comparison columns) counts even above the reference; re-cuts and "
    "repeated charts earn nothing and count as redundancy. Fewer outputs than the reference are fine when they explain more.")


def load_reference() -> dict:
    return json.loads(REFERENCE_PATH.read_text()) if REFERENCE_PATH.exists() else {}


def build_reference(pkls: list[str | Path], dst: Path = REFERENCE_PATH) -> dict:
    """Average extra tables and charts per case id over the given (default-harness) eval pickles."""
    import pickle
    import statistics as st
    per: dict[str, list] = {}
    for p in pkls:
        for r in pickle.loads(Path(p).read_bytes()):
            if r.get("report") is not None:
                per.setdefault(r["id"], []).append((len(r["report"].extra_tables), len(r["report"].charts)))
    ref = {cid: {"extra_tables": round(st.mean(t for t, _ in v), 2), "charts": round(st.mean(c for _, c in v), 2), "n": len(v)}
           for cid, v in sorted(per.items())}
    dst.write_text(json.dumps({"source": [str(p) for p in pkls], "cases": ref}, indent=1))
    return ref
_ENV = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}


def judge_run_cli(run: dict, columns: list[str], model: str = "sonnet", effort: str | None = None,
                  retries: int = 2, timeout: int = 300, reference: dict | None = None) -> dict:
    rep = run["report"]
    if rep is None:
        return {"id": run["id"], "rep": run["rep"], "error": "no report"}
    user = (f"question: {run.get('question', '')}\n\navailable_columns: {columns}\n\n"
            f"report (digest):\n{digest(rep)}")
    tag = f"cli:{model}+{JUDGE_VERSION}"
    if reference:
        user += "\n\n" + VOLUME_NOTE.format(tables=len(rep.extra_tables), charts=len(rep.charts),
                                            ref_tables=reference["extra_tables"], ref_charts=reference["charts"])
        tag += "+volref"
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
                        "_judge": tag, "_secs": round(res.get("duration_ms", 0) / 1000, 1)}
            err = str(res.get("result"))[:300]
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"[:300]
    return {"id": run["id"], "rep": run["rep"], "error": err}


def judge_many_cli(runs: list[dict], model: str = "sonnet", workers: int = 6, effort: str | None = None,
                   use_reference: bool = True) -> list[dict]:
    from evalcore import ALL_CASES
    cases = {c.id: c for c in ALL_CASES}
    for r in runs:
        r.setdefault("question", cases[r["id"]].question)
    cols = {cid: columns_of(cases[cid]) for cid in {r["id"] for r in runs}}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        ref = load_reference().get("cases", {}) if use_reference else {}
        return list(pool.map(lambda r: judge_run_cli(r, cols[r["id"]], model, effort, reference=ref.get(r["id"])), runs))

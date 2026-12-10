"""Shared eval machinery: run one suite case through the analyze node and score it.

Used by 03_hard_eval.py (CLI) and 05_improve.py (the meta-agent's `evaluate` tool). Runs are meant
for worker *processes* (JAZ's exec timeout needs each run on its process's main thread).
"""

import sqlite3
import sys
import time
from pathlib import Path

PLAYGROUND = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(PLAYGROUND), str(PLAYGROUND / "analyze")]

import pandas as pd  # noqa: E402
from jaz.hooks import Hook, TrajectoryDirectoryRecorder  # noqa: E402
from lab import live  # noqa: E402

from analyst import VARIANTS, analyze  # noqa: E402
from suite import CASES, Ctx  # noqa: E402
from suite_northwind import CASES as NW_CASES  # noqa: E402

DATASETS = {
    "chinook": (PLAYGROUND / "data" / "chinook.sqlite", PLAYGROUND / "analyze" / "semantic.md"),
    "northwind": (PLAYGROUND / "data" / "northwind.sqlite", PLAYGROUND / "analyze" / "semantic_northwind.md"),
}
from wide import widen_cases  # noqa: E402

from dataclasses import replace as _replace  # noqa: E402
from suite import kept_previous, mentions  # noqa: E402

CK_WIDE = widen_cases(CASES, DATASETS["chinook"][0])
NW_WIDE = widen_cases(NW_CASES, DATASETS["northwind"][0])
# Wide extracts carry MediaTypeId / SupplierID (ids, not the names or countries asked for), so these
# follow-ups become partly answerable: require only the kept answer and an explicit note of the gap.
_WIDE_CHECKS = {
    "followup_out_of_scope_wide": [("kept_previous", kept_previous), ("notes_gap", mentions(r"media", fields=("warnings", "assumptions", "summary")))],
    "nw_followup_out_of_scope_wide": [("kept_previous", kept_previous), ("notes_gap", mentions(r"supplier", fields=("warnings", "assumptions", "summary")))],
}
CK_WIDE = [_replace(c, checks=_WIDE_CHECKS.get(c.id, c.checks)) for c in CK_WIDE]
NW_WIDE = [_replace(c, checks=_WIDE_CHECKS.get(c.id, c.checks)) for c in NW_WIDE]
SUITES = {"chinook": CASES, "northwind": NW_CASES, "chinook_wide": CK_WIDE, "northwind_wide": NW_WIDE}
ALL_CASES = CASES + NW_CASES + CK_WIDE + NW_WIDE
OUT = PLAYGROUND / "out"


class Meter(Hook):
    """Steps, REPL errors, tokens and billed cost across the invoke tree."""

    def __init__(self):
        super().__init__()
        self.calls = self.errors = self.prompt_tokens = self.completion_tokens = 0
        self.cost = 0.0
        self.error_kinds: list[str] = []

    def on_llm_query_complete(self, event):
        r = event.response
        self.calls += 1
        self.prompt_tokens += r.prompt_tokens or 0
        self.completion_tokens += r.completion_tokens or 0
        self.cost += r.cost_usd or 0.0
        return []

    def on_repl_exec_complete(self, event):
        exc = getattr(event.exec_result, "exception", None)
        if exc is not None and type(event.exec_result).__name__ == "Continue":
            self.errors += 1
            self.error_kinds.append(type(exc).__name__)
        return []


def query(sql: str, dataset: str = "chinook") -> pd.DataFrame:
    db = DATASETS[dataset][0]
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
        return pd.read_sql_query(sql, con)


def run_case(case_id: str, model: str, rep: int, run_dir: str, variant: str = "both", guidance: str = "",
             skills: dict | None = None) -> dict:
    """Run one case once; `run_dir` names the trajectory folder under out/traj/."""
    case = next(c for c in ALL_CASES if c.id == case_id)
    q = lambda sql: query(sql, case.dataset)  # noqa: E731
    semantic = DATASETS[case.dataset][1].read_text()
    data = q(case.sql)
    if case.mutate:
        data = case.mutate(data)
    previous = case.previous(q) if case.previous else None
    from playbook import make_library
    lib = make_library(skills) if skills else None
    meter, t0 = Meter(), time.time()
    report = err = None
    traj_dir = OUT / "traj" / run_dir / f"{case.id}_r{rep}"
    traj = TrajectoryDirectoryRecorder(traj_dir)
    try:
        with live(model, max_cost=1.0, max_calls=25, max_iterations=20), meter, traj:
            report = analyze(case.question, case.sql, data, semantic, previous=previous, opts=VARIANTS[variant], guidance=guidance, skills=lib)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"[:500]
    checks = []
    if report is not None:
        for name, chk in case.checks:
            try:
                ok, detail = chk(report, Ctx(q, data, previous))
            except Exception as e:
                ok, detail = False, f"check crashed: {type(e).__name__}: {e}"
            checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return {
        "id": case.id, "dataset": case.dataset, "category": case.category, "rep": rep, "variant": variant, "rows_in": len(data),
        "passed": bool(checks) and all(c["ok"] for c in checks), "checks": checks, "error": err,
        "steps": meter.calls, "repl_errors": meter.errors, "error_kinds": meter.error_kinds,
        "prompt_tokens": meter.prompt_tokens, "completion_tokens": meter.completion_tokens,
        "cost": round(meter.cost, 5), "seconds": round(time.time() - t0, 1),
        "skills_read": list(lib.reads) if lib else [],
        "plan_secs": (getattr(report, "plan", None) or {}).get("secs"),
        "plan_calls": len((getattr(report, "plan", None) or {}).get("calls", [])),
        "traj_dir": str(traj_dir), "report": report,
    }

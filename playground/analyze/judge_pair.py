"""Pairwise judge: which of two reports on the same question gives the user more depth and insight?

Absolute 1-5 scores tie too often to separate two good reports (8 of 12 decisive user picks tied,
2026-12-11). This judge sees both reports at once, runs twice with the sides swapped, and only
counts a winner when both orders agree (position bias cancels; disagreement = tie).
Runs headless `claude -p` on the Claude login (no ANTHROPIC_API_KEY), like judge_cli.py.
"""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor

from judge import digest
from judge_cli import _CWD, _ENV

PAIR_VERSION = "pair1"

SYSTEM = """You are a senior analytics lead. Two analysts answered the same business question from the same
data. Decide which report gives the business user MORE DEPTH AND INSIGHT. Correctness of the numbers is
checked elsewhere: do not re-check arithmetic.

How to compare:
1. The answer: does each report answer exactly what was asked? A report that invents a measure the data
   does not have, or returns no usable answer while the other does, loses unless the other is worse.
2. The extra tables are the main evidence. For each table read its TITLE (does it state a conclusion with a
   number?) and its COLUMNS (are the deciding quantities side by side: counts, value per event, ratios,
   share of a change, rank by two measures?). A table that answers its own question beats a re-cut.
3. The summary: findings with numbers, comparisons and reasons beat descriptions of the tables.
4. Charts weigh little; they usually repeat tables.
5. More tables is not better by itself; judge what the user learns.
6. If neither report has an answer (for example the data is empty) and neither adds useful context, it is a tie.

Write `evidence` first (3-6 short lines comparing the two, quoting titles or numbers), then `winner`
("A", "B" or "tie") and `margin` ("slight" or "clear")."""

SCHEMA = {
    "type": "object",
    "properties": {
        "evidence": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 8},
        "winner": {"type": "string", "enum": ["A", "B", "tie"]},
        "margin": {"type": "string", "enum": ["slight", "clear"]},
    },
    "required": ["evidence", "winner", "margin"],
}


def _digest(rep) -> str:
    return "NO REPORT (the run failed)" if rep is None else digest(rep)


def _call(question: str, a, b, model: str, timeout: int = 300, retries: int = 2) -> dict:
    user = f"question: {question}\n\n=== REPORT A ===\n{_digest(a)}\n\n=== REPORT B ===\n{_digest(b)}"
    cmd = ["claude", "-p", "--model", model, "--no-session-persistence", "--output-format", "json",
           "--system-prompt", SYSTEM, "--tools", "", "--setting-sources", "", "--strict-mcp-config",
           "--disable-slash-commands", "--json-schema", json.dumps(SCHEMA)]
    err = ""
    for _ in range(retries + 1):
        try:
            p = subprocess.run(cmd + ["--", user], cwd=_CWD, env=_ENV, capture_output=True, text=True, timeout=timeout)
            res = json.loads(p.stdout)
            so = res.get("structured_output")
            if so and not res.get("is_error"):
                return so
            err = str(res.get("result"))[:300]
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"[:300]
    return {"error": err}


def judge_pair(question: str, rep_x, rep_y, model: str = "sonnet") -> dict:
    """Winner between x and y: 'x', 'y' or 'tie' (both orders must agree)."""
    first = _call(question, rep_x, rep_y, model)   # x = A
    second = _call(question, rep_y, rep_x, model)  # y = A
    w1 = {"A": "x", "B": "y"}.get(first.get("winner"), "tie")
    w2 = {"A": "y", "B": "x"}.get(second.get("winner"), "tie")
    winner = w1 if w1 == w2 else "tie"
    return {"winner": winner, "orders": [w1, w2], "margins": [first.get("margin"), second.get("margin")],
            "evidence": [first.get("evidence"), second.get("evidence")],
            "errors": [r.get("error") for r in (first, second) if r.get("error")], "_judge": f"cli:{model}+{PAIR_VERSION}"}


def judge_pairs(items: list[tuple[str, str, object, object]], model: str = "sonnet", workers: int = 8) -> dict:
    """items = [(case_id, question, report_x, report_y)] -> {case_id: judge_pair result}."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        res = list(pool.map(lambda it: judge_pair(it[1], it[2], it[3], model), items))
    return {it[0]: r for it, r in zip(items, res)}

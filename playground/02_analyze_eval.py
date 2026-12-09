"""Analyze-phase eval on Chinook: phase-1 SQL rows → JAZ pandas agent → AnalysisReport.

Run from repo root:  .venv/bin/python playground/02_analyze_eval.py [sonnet] [case_id ...]
Writes playground/out/analyze_<model>.html (tables + Vega-Lite charts) and prints a score table.

✅ 2026-12-09, 5 Chinook cases, both models 100% (incl. the Invoice.Total double-count trap):
  QWEN   avg ~9 calls · 44-123s · ~$0.007/case · 3 charts each
  SONNET avg  4 calls · 13-29s  · ~$0.054/case · 2-3 charts
  Qwen's extra steps are pandas slips (KeyError, SyntaxError, missing `import pandas`), plus
  the "no return after print" rule. Those are candidates for a learned playbook.
"""

import json
import sqlite3
import sys
import time
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))

from lab import *  # noqa: E402,F403
from jaz.hooks import Hook, TrajectoryDirectoryRecorder  # noqa: E402

import pandas as pd  # noqa: E402
from analyst import AnalysisReport, analyze  # noqa: E402
from cases import CASES  # noqa: E402

HERE = Path(__file__).parent
DB = HERE / "data" / "chinook.sqlite"
SEMANTIC = (HERE / "analyze" / "semantic.md").read_text()
OUT = HERE / "out"


class Meter(Hook):
    """Count LLM calls, tokens and cost across the invoke tree."""

    def __init__(self):
        super().__init__()
        self.calls = self.prompt_tokens = self.completion_tokens = 0
        self.cost = 0.0

    def on_llm_query_complete(self, event):
        r = event.response
        self.calls += 1
        self.prompt_tokens += r.prompt_tokens or 0
        self.completion_tokens += r.completion_tokens or 0
        self.cost += r.cost_usd or 0.0
        return []


def query(sql: str) -> pd.DataFrame:
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as con:  # read-only, like phase 1 would be
        return pd.read_sql_query(sql, con)


def score(report: AnalysisReport, truth: pd.DataFrame) -> float:
    """Fraction of truth (key, value) rows found in the answer table (value within 0.01)."""
    t = report.answer_table
    num_cols = [c for c in t.columns if pd.api.types.is_numeric_dtype(t[c])]
    best = 0.0
    for kc in t.columns:
        keys = t[kc].astype(str).str.strip()
        for vc in num_cols:
            got = dict(zip(keys, t[vc]))
            hits = sum(
                1 for k, v in zip(truth["key"], truth["value"])
                if k in got and pd.notna(got[k]) and abs(float(got[k]) - v) <= 0.01
            )
            best = max(best, hits / len(truth))
    return best


def render(results, model: str) -> Path:
    OUT.mkdir(exist_ok=True)
    parts, n = [], 0
    for case, rep, err, meta in results:
        parts.append(f"<section><h2>{escape(case.id)}</h2><p class=q>{escape(case.question)}</p>")
        parts.append(f"<p class=meta>{escape(meta)}</p><details><summary>phase-1 SQL</summary><pre>{escape(case.sql.strip())}</pre></details>")
        if err:
            parts.append(f"<pre class=err>{escape(err)}</pre></section>")
            continue
        parts.append(f"<p>{escape(rep.summary)}</p><h3>Answer</h3>{rep.answer_table.to_html(index=False)}")
        for title, tbl in rep.extra_tables.items():
            parts.append(f"<h3>{escape(title)}</h3>{tbl.head(30).to_html()}")
        for c in rep.charts:
            n += 1
            spec = json.dumps(c.vega_lite, default=str)
            parts.append(f"<h3>{escape(c.title)}</h3><div id=c{n}></div><script>vegaEmbed('#c{n}', {spec}, {{actions:false}}).catch(e=>document.getElementById('c{n}').innerText='chart error: '+e)</script>")
        if rep.assumptions:
            parts.append("<h3>Assumptions</h3><ul>" + "".join(f"<li>{escape(a)}</li>" for a in rep.assumptions) + "</ul>")
        parts.append("</section>")
    html = f"""<!doctype html><meta charset=utf-8><title>Analyze eval · {escape(model)}</title>
<script src="https://cdn.jsdelivr.net/npm/vega@5"></script><script src="https://cdn.jsdelivr.net/npm/vega-lite@5"></script>
<script src="https://cdn.jsdelivr.net/npm/vega-embed@6"></script>
<style>body{{font:14px system-ui;max-width:1000px;margin:2em auto;color:#222}}table{{border-collapse:collapse;margin:.5em 0}}
td,th{{border:1px solid #ddd;padding:3px 8px;text-align:right}}section{{border-top:2px solid #333;margin-top:2em}}.vega-embed{{width:100%}}
.q{{font-size:16px;font-weight:600}}.meta{{color:#666}}.err{{color:#b00;white-space:pre-wrap}}</style>
<h1>Analyze-phase eval: {escape(model)}</h1>{''.join(parts)}"""
    path = OUT / f"analyze_{model.split('/')[-1]}.html"
    path.write_text(html)
    return path


def main():
    args = sys.argv[1:]
    model = SONNET if "sonnet" in args else QWEN
    wanted = [a for a in args if a != "sonnet"]
    cases = [c for c in CASES if not wanted or c.id in wanted]
    results, rows = [], []
    for case in cases:
        data, truth = query(case.sql), query(case.truth_sql)
        meter, t0 = Meter(), time.time()
        rep = err = None
        try:
            traj = TrajectoryDirectoryRecorder(OUT / "traj" / model.split("/")[-1] / case.id)
            with live(model, max_cost=1.0, max_calls=25, max_iterations=20), meter, traj:
                rep = analyze(case.question, case.sql, data, SEMANTIC)
        except Exception as e:  # keep going: one failed case is a data point
            err = f"{type(e).__name__}: {e}"
        dt = time.time() - t0
        s = score(rep, truth) if rep else 0.0
        meta = (f"rows in: {len(data)} · score {s:.0%} · {meter.calls} calls · {dt:.0f}s · "
                f"{meter.prompt_tokens:,} in / {meter.completion_tokens:,} out tok · ${meter.cost:.4f}")
        results.append((case, rep, err, meta))
        rows.append((case.id, f"{s:.0%}", meter.calls, f"{dt:.0f}s", f"${meter.cost:.4f}", "ERR" if err else len(rep.charts)))
        print(f"{case.id:30} {meta}" + (f"\n   ! {err[:300]}" if err else ""), flush=True)
    path = render(results, model)
    print("\ncase                           score calls time  cost     charts")
    for r in rows:
        print(f"{r[0]:30} {r[1]:>5} {r[2]:>5} {r[3]:>5} {r[4]:>8} {r[5]}")
    print("report:", path.resolve())


if __name__ == "__main__":
    main()

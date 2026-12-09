"""Hard eval (v2) of the analyze node: 16 cases × 7 categories, Qwen via OpenRouter.

Run from repo root:  .venv/bin/python playground/03_hard_eval.py [sonnet] [--repeat N] [--workers N] [case_id|category ...]
Speed metric = steps (LLM calls), not wall time (OpenRouter latency ≠ production vLLM).
Writes playground/out/hard_<model>_<stamp>.{html,json}. Cases run in parallel *processes*
(JAZ's exec timeout uses SIGALRM, which needs each run on its process's main thread).
"""

import argparse
import pickle
import json
import sqlite3
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))

from lab import *  # noqa: E402,F403
from jaz.hooks import Hook, TrajectoryDirectoryRecorder  # noqa: E402

import pandas as pd  # noqa: E402
from analyst import VARIANTS, analyze  # noqa: E402
from suite import CASES, Ctx  # noqa: E402

HERE = Path(__file__).parent
DB = HERE / "data" / "chinook.sqlite"
SEMANTIC = (HERE / "analyze" / "semantic.md").read_text()
OUT = HERE / "out"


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


def query(sql: str) -> pd.DataFrame:
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as con:
        return pd.read_sql_query(sql, con)


def run_case(case_id: str, model: str, rep: int, stamp: str, variant: str = "baseline") -> dict:
    case = next(c for c in CASES if c.id == case_id)
    data = query(case.sql)
    if case.mutate:
        data = case.mutate(data)
    previous = case.previous(query) if case.previous else None
    meter, t0 = Meter(), time.time()
    report = err = None
    traj = TrajectoryDirectoryRecorder(OUT / "traj" / f"hard_{stamp}_{variant}" / f"{case.id}_r{rep}")
    try:
        with live(model, max_cost=1.0, max_calls=25, max_iterations=20), meter, traj:
            report = analyze(case.question, case.sql, data, SEMANTIC, previous=previous, opts=VARIANTS[variant])
    except Exception as e:
        err = f"{type(e).__name__}: {e}"[:500]
    checks = []
    if report is not None:
        for name, chk in case.checks:
            try:
                ok, detail = chk(report, Ctx(query, data, previous))
            except Exception as e:
                ok, detail = False, f"check crashed: {type(e).__name__}: {e}"
            checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return {
        "id": case.id, "category": case.category, "rep": rep, "variant": variant, "rows_in": len(data),
        "passed": bool(checks) and all(c["ok"] for c in checks), "checks": checks, "error": err,
        "steps": meter.calls, "repl_errors": meter.errors, "error_kinds": meter.error_kinds,
        "prompt_tokens": meter.prompt_tokens, "completion_tokens": meter.completion_tokens,
        "cost": round(meter.cost, 5), "seconds": round(time.time() - t0, 1),
        "report": report,
    }


def render(results: list[dict], model: str, path: Path) -> None:
    parts, n = [], 0
    for r in results:
        badge = "✅" if r["passed"] else "❌"
        parts.append(f"<section><h2>{badge} {escape(r['id'])} <small>[{r['category']}] r{r['rep']}</small></h2>")
        case = next(c for c in CASES if c.id == r["id"])
        parts.append(f"<p class=q>{escape(case.question)}</p><p class=meta>{r['rows_in']} rows in · {r['steps']} steps · "
                     f"{r['repl_errors']} REPL errors {escape(str(r['error_kinds']))} · {r['prompt_tokens']:,} in tok · ${r['cost']:.4f}</p>")
        parts.append("<ul>" + "".join(f"<li>{'✓' if c['ok'] else '✗'} <b>{escape(c['name'])}</b>: {escape(c['detail'])}</li>" for c in r["checks"]) + "</ul>")
        rep = r["report"]
        if r["error"] or rep is None:
            parts.append(f"<pre class=err>{escape(r['error'] or 'no report')}</pre></section>")
            continue
        if rep.warnings:
            parts.append("<div class=warn><b>Warnings</b><ul>" + "".join(f"<li>{escape(w)}</li>" for w in rep.warnings) + "</ul></div>")
        parts.append(f"<p>{escape(rep.summary)}</p><h3>Answer</h3>{rep.answer_table.head(30).to_html(index=False)}")
        for title, tbl in rep.extra_tables.items():
            parts.append(f"<h3>{escape(title)}</h3>{tbl.head(30).to_html()}")
        for c in rep.charts:
            n += 1
            spec = json.dumps(c.vega_lite, default=str)
            parts.append(f"<h3>{escape(c.title)}</h3><div id=c{n}></div><script>vegaEmbed('#c{n}', {spec}, {{actions:false}})"
                         f".catch(e=>document.getElementById('c{n}').innerText='chart error: '+e)</script>")
        if rep.assumptions:
            parts.append("<h3>Assumptions</h3><ul>" + "".join(f"<li>{escape(a)}</li>" for a in rep.assumptions) + "</ul>")
        parts.append("</section>")
    path.write_text(f"""<!doctype html><meta charset=utf-8><title>Hard eval · {escape(model)}</title>
<script src="https://cdn.jsdelivr.net/npm/vega@5"></script><script src="https://cdn.jsdelivr.net/npm/vega-lite@5"></script>
<script src="https://cdn.jsdelivr.net/npm/vega-embed@6"></script>
<style>body{{font:14px system-ui;max-width:1000px;margin:2em auto;color:#222}}table{{border-collapse:collapse;margin:.5em 0}}
td,th{{border:1px solid #ddd;padding:3px 8px;text-align:right}}section{{border-top:2px solid #333;margin-top:2em}}
.vega-embed{{width:100%}}.q{{font-size:16px;font-weight:600}}.meta{{color:#666}}.err{{color:#b00;white-space:pre-wrap}}
.warn{{background:#fff4e5;border-left:4px solid #f08c00;padding:4px 12px}}</style>
<h1>Hard eval: {escape(model)}</h1>{''.join(parts)}""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("filters", nargs="*")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--variant", default="both", choices=list(VARIANTS))
    a = ap.parse_args()
    model = SONNET if "sonnet" in a.filters else QWEN
    f = [x for x in a.filters if x != "sonnet"]
    cases = [c for c in CASES if not f or c.id in f or c.category in f]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    jobs = [(c.id, rep) for rep in range(a.repeat) for c in cases]
    results = []
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        futs = {pool.submit(run_case, cid, model, rep, stamp, a.variant): (cid, rep) for cid, rep in jobs}
        for fut in as_completed(futs):
            r = fut.result()
            results.append(r)
            fails = [c["name"] for c in r["checks"] if not c["ok"]]
            print(f"{'PASS' if r['passed'] else 'FAIL'} {r['id']:28} r{r['rep']} steps={r['steps']:>2} "
                  f"errs={r['repl_errors']}" + (f" failed={fails}" if fails else "") + (f" ERROR {r['error'][:150]}" if r["error"] else ""), flush=True)
    order = {c.id: i for i, c in enumerate(CASES)}
    results.sort(key=lambda r: (order[r["id"]], r["rep"]))

    OUT.mkdir(exist_ok=True)
    tag = f'{model.split("/")[-1]}_{a.variant}'
    render(results, model, OUT / f"hard_{tag}_{stamp}.html")
    (OUT / f"hard_{tag}_{stamp}.pkl").write_bytes(pickle.dumps(results))  # re-score later without LLM calls
    (OUT / f"hard_{tag}_{stamp}.json").write_text(json.dumps([{k: v for k, v in r.items() if k != "report"} for r in results], indent=1))

    by = defaultdict(list)
    for r in results:
        by[r["category"]].append(r)
    print(f"\n{'category':14} pass   checks  steps(avg) repl_errs(avg)")
    for cat, rs in by.items():
        ck = [c for r in rs for c in r["checks"]]
        print(f"{cat:14} {sum(r['passed'] for r in rs)}/{len(rs):<4} {sum(c['ok'] for c in ck)}/{len(ck):<6} "
              f"{sum(r['steps'] for r in rs)/len(rs):>6.1f}     {sum(r['repl_errors'] for r in rs)/len(rs):>6.1f}")
    ck = [c for r in results for c in r["checks"]]
    steps = sorted(r["steps"] for r in results)
    print(f"{'TOTAL':14} {sum(r['passed'] for r in results)}/{len(results):<4} {sum(c['ok'] for c in ck)}/{len(ck):<6} "
          f"{sum(steps)/len(steps):>6.1f} (median {steps[len(steps)//2]}, max {steps[-1]})  "
          f"cost ${sum(r['cost'] for r in results):.3f}")
    print("report:", (OUT / f"hard_{tag}_{stamp}.html").resolve())


if __name__ == "__main__":
    main()

"""Hard eval (v2) of the analyze node: 16 cases × 7 categories, Qwen via OpenRouter.

Run from repo root:  .venv/bin/python playground/03_hard_eval.py [sonnet] [--repeat N] [--workers N] [case_id|category ...]
Speed metric = steps (LLM calls), not wall time (OpenRouter latency ≠ production vLLM).
Writes playground/out/hard_<model>_<stamp>.{html,json}. Cases run in parallel *processes*
(JAZ's exec timeout uses SIGALRM, which needs each run on its process's main thread).
"""

import argparse
import pickle
import json
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))

from evalcore import ALL_CASES, OUT, SUITES, run_case  # noqa: E402
from lab import QWEN, SONNET  # noqa: E402
from analyst import VARIANTS  # noqa: E402
from render_bits import CSS as STATUS_CSS, answer_html, status_banner  # noqa: E402


def render(results: list[dict], model: str, path: Path) -> None:
    parts, n = [], 0
    for r in results:
        badge = "✅" if r["passed"] else "❌"
        parts.append(f"<section><h2>{badge} {escape(r['id'])} <small>[{r['category']}] r{r['rep']}</small></h2>")
        case = next(c for c in ALL_CASES if c.id == r["id"])
        parts.append(f"<p class=q>{escape(case.question)}</p><p class=meta>{r['rows_in']} rows in · {r['steps']} steps · "
                     f"{r['repl_errors']} REPL errors {escape(str(r['error_kinds']))} · {r['prompt_tokens']:,} in tok · ${r['cost']:.4f}</p>")
        parts.append("<ul>" + "".join(f"<li>{'✓' if c['ok'] else '✗'} <b>{escape(c['name'])}</b>: {escape(c['detail'])}</li>" for c in r["checks"]) + "</ul>")
        rep = r["report"]
        if r["error"] or rep is None:
            parts.append(f"<pre class=err>{escape(r['error'] or 'no report')}</pre></section>")
            continue
        if rep.warnings:
            parts.append("<div class=warn><b>Warnings</b><ul>" + "".join(f"<li>{escape(w)}</li>" for w in rep.warnings) + "</ul></div>")
        parts.append(f"{status_banner(rep)}<p>{escape(rep.summary)}</p><h3>Answer</h3>{answer_html(rep, 30)}")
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
<style>{STATUS_CSS}body{{font:14px system-ui;max-width:1000px;margin:2em auto;color:#222}}table{{border-collapse:collapse;margin:.5em 0}}
td,th{{border:1px solid #ddd;padding:3px 8px;text-align:right}}section{{border-top:2px solid #333;margin-top:2em}}
.vega-embed{{width:100%}}.q{{font-size:16px;font-weight:600}}.meta{{color:#666}}.err{{color:#b00;white-space:pre-wrap}}
.warn{{background:#fff4e5;border-left:4px solid #f08c00;padding:4px 12px}}</style>
<h1>Hard eval: {escape(model)}</h1>{''.join(parts)}""")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("filters", nargs="*")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--suite", default="chinook", choices=list(SUITES))
    ap.add_argument("--workers", type=int, default=28)
    ap.add_argument("--variant", default="v23", choices=list(VARIANTS))
    ap.add_argument("--guidance", help="text file appended to the task as learned guidance (e.g. a playbook)")
    ap.add_argument("--playbook", default=str(Path(__file__).parent / "analyze/playbooks/pb_default.json"),
                    help="playbook v2 JSON (guidance + skills library); default = the anchored pb_default.json; 'none' = no playbook")
    a = ap.parse_args()
    model = SONNET if "sonnet" in a.filters else QWEN
    f = [x for x in a.filters if x != "sonnet"]
    cases = [c for c in SUITES[a.suite] if not f or c.id in f or c.category in f]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    guidance = Path(a.guidance).read_text() if a.guidance else ""
    gtag = f"+{Path(a.guidance).stem}" if a.guidance else ""
    skills = None
    if a.playbook and a.playbook != "none":
        from playbook import Playbook
        pb = Playbook.load(Path(a.playbook))
        guidance, skills, gtag = pb.guidance(), pb.skill_dict(), f"+{Path(a.playbook).stem}"
    jobs = [(c.id, rep) for rep in range(a.repeat) for c in cases]
    results = []
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        futs = {pool.submit(run_case, cid, model, rep, f"hard_{stamp}_{a.variant}{gtag}", a.variant, guidance, skills): (cid, rep) for cid, rep in jobs}
        for fut in as_completed(futs):
            r = fut.result()
            results.append(r)
            fails = [c["name"] for c in r["checks"] if not c["ok"]]
            print(f"{'PASS' if r['passed'] else 'FAIL'} {r['id']:28} r{r['rep']} steps={r['steps']:>2} "
                  f"errs={r['repl_errors']}" + (f" failed={fails}" if fails else "") + (f" ERROR {r['error'][:150]}" if r["error"] else ""), flush=True)
    order = {c.id: i for i, c in enumerate(ALL_CASES)}
    results.sort(key=lambda r: (order[r["id"]], r["rep"]))

    OUT.mkdir(exist_ok=True)
    tag = f'{model.split("/")[-1]}_{a.variant}{gtag}' + ("" if a.suite == "chinook" else f"_{a.suite}")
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

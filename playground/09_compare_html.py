"""Side-by-side HTML of two eval runs (e.g. playbook v1.1 vs v2) with depth-judge scores.

Run from repo root:  .venv/bin/python playground/09_compare_html.py <left.pkl> <right.pkl> [<left2.pkl> <right2.pkl> ...] --labels v1.1 v2 --out name.html
Pairs runs by case id (rep 0 of each).
Reads <run>.judge.json next to each pkl when present.
"""

import argparse
import json
import pickle
import statistics as st
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))

from evalcore import ALL_CASES, OUT  # noqa: E402
from render_bits import CSS as STATUS_CSS, answer_html, status_banner  # noqa: E402

CASES = {c.id: c for c in ALL_CASES}
_n = 0


def load(paths: list[Path]) -> tuple[dict, dict]:
    runs, judge = {}, {}
    for p in paths:
        for r in pickle.loads(p.read_bytes()):
            if r["rep"] == 0:
                runs.setdefault(r["id"], r)
        jf = p.with_suffix(".judge.json")
        if jf.exists():
            for j in json.loads(jf.read_text()):
                if j.get("rep") == 0 and "depth" in j:
                    judge[j["id"]] = j
    return runs, judge


def chart_html(c) -> str:
    global _n
    _n += 1
    spec = json.dumps(c.vega_lite, default=str)
    return (f"<h4>📊 {escape(c.title)}</h4><div id=c{_n} class=chart></div><script>vegaEmbed('#c{_n}', {spec}, {{actions:false}})"
            f".catch(e=>document.getElementById('c{_n}').innerText='chart error: '+e)</script>")


def column(r: dict | None, j: dict | None) -> str:
    if r is None:
        return "<div class=col><i>not run</i></div>"
    badge = "✅" if r["passed"] else "❌"
    out = [f"<div class=col><p class=meta>{badge} {r['steps']} steps · {r['repl_errors']} errors"
           + (f" · skills read: {escape(', '.join(r.get('skills_read', [])) or '-')}" if "skills_read" in r else "") + "</p>"]
    if j:
        out.append(f"<div class=judge><b>depth {j['depth']}/5</b> · relevance {j['relevance']}/5 · chart fit {j.get('chart_fit', '-')}/5 · findings {j.get('findings_quality', '-')}/5 · <b>insight {j.get('insight', '-')}/5</b> · redundant charts {j['redundant_charts']}"
                   f"<br><b>perspectives ({len(j['perspectives'])}):</b> {escape('; '.join(j['perspectives']))}"
                   f"<br><b>missed:</b> {escape('; '.join(j['missed_opportunities']))}"
                   + (f"<br><b>judge evidence:</b> {escape(' / '.join(j['evidence']))}" if j.get('evidence') else "") + "</div>")
    plan = getattr(r.get("report"), "plan", None)
    if plan:
        out.append(f"<details><summary>planner: {len(plan['tasks'])} tasks, {len(plan['calls'])} calls, {plan['secs']} s</summary><ol>"
                   + "".join(f"<li>[{escape(str(t.get('output')))}] {escape(str(t.get('title')))}<br><small>{escape(str(t.get('finding')))}</small></li>" for t in plan["tasks"])
                   + "</ol></details>")
    fails = [c for c in r["checks"] if not c["ok"]]
    if fails:
        out.append("<ul class=err>" + "".join(f"<li>✗ {escape(c['name'])}: {escape(c['detail'])}</li>" for c in fails) + "</ul>")
    rep = r["report"]
    if rep is None:
        out.append(f"<pre class=err>{escape(r['error'] or 'no report')}</pre></div>")
        return "".join(out)
    out.append(status_banner(rep))
    out.append(f"<p>{escape(rep.summary)}</p>")
    if rep.warnings:
        out.append("<details class=warn><summary>Warnings ({})</summary><ul>{}</ul></details>".format(
            len(rep.warnings), "".join(f"<li>{escape(w)}</li>" for w in rep.warnings)))
    out.append(f"<h4>Answer</h4>{answer_html(rep)}")
    for c in rep.charts:
        out.append(chart_html(c))
    for title, t in rep.extra_tables.items():
        out.append(f"<details><summary>🧮 {escape(title)} ({len(t)} rows)</summary>{t.head(15).to_html()}</details>")
    out.append("</div>")
    return "".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pkls", nargs="+")
    ap.add_argument("--labels", nargs="+", default=None, help="one label per pkl (2 or more configs side by side)")
    ap.add_argument("--out", default="compare.html")
    a = ap.parse_args()
    ps = [Path(p) for p in a.pkls]
    labels = a.labels or [p.stem for p in ps]
    assert len(labels) == len(ps), "one label per pkl"
    cfgs = [load([p]) for p in ps]  # [(runs, judge)] per config
    ids = list(dict.fromkeys(i for runs, _ in cfgs for i in runs))

    def agg(runs, js, ids):
        jj = [js[i] for i in ids if i in js]
        rs = [runs[i] for i in ids if i in runs]
        return (f"{sum(r['passed'] for r in rs)}/{len(rs)} pass · {st.mean(r['steps'] for r in rs):.2f} steps · "
                f"depth {st.mean(j['depth'] for j in jj):.2f} · findings {st.mean(j.get('findings_quality', 3) for j in jj):.2f} · "
                f"<b>insight {st.mean(j.get('insight', 0) for j in jj):.2f}</b> · perspectives {st.mean(len(j['perspectives']) for j in jj):.2f} · "
                f"redundant {st.mean(j['redundant_charts'] for j in jj):.2f} · chart fit {st.mean(j.get('chart_fit', 3) for j in jj):.2f} · "
                f"tables {st.mean(len(r['report'].extra_tables) for r in rs if r['report']):.2f} · charts {st.mean(len(r['report'].charts) for r in rs if r['report']):.2f}") if jj else ""

    head = ("<table class=sum><tr><th></th>" + "".join(f"<th>{escape(lb)}</th>" for lb in labels) + "</tr>"
            "<tr><td>all cases (rep 0)</td>" + "".join(f"<td>{agg(r, j, ids)}</td>" for r, j in cfgs) + "</tr></table>")
    secs = []
    for i in ids:
        scores = [j.get(i, {}) for _, j in cfgs]
        delta = (" <span class=d>" + " → ".join(f"d{x.get('depth', '-')}/i{x.get('insight', '-')}" for x in scores) + "</span>")
        case = CASES[i]
        secs.append(f"<section id={i}><h2>{escape(i)} <small>[{case.category}]</small>{delta}</h2><p class=q>{escape(case.question)}</p>"
                    "<div class=row>" + "".join(f"<div class=lab>{escape(lb)}</div>" for lb in labels) + "</div>"
                    "<div class=row>" + "".join(column(r.get(i), j.get(i)) for r, j in cfgs) + "</div></section>")
    toc = " · ".join(f"<a href='#{i}'>{escape(i.replace('_wide', ''))}</a>" for i in ids)
    dst = OUT / a.out
    dst.write_text(f"""<!doctype html><meta charset=utf-8><title>{escape(" vs ".join(labels))}</title>
<script src="https://cdn.jsdelivr.net/npm/vega@5"></script><script src="https://cdn.jsdelivr.net/npm/vega-lite@5"></script>
<script src="https://cdn.jsdelivr.net/npm/vega-embed@6"></script>
<style>{STATUS_CSS}body{{font:13px system-ui;margin:1.5em;color:#222}}table{{border-collapse:collapse;margin:.4em 0;font-size:12px}}
td,th{{border:1px solid #ddd;padding:2px 6px;text-align:right}}section{{border-top:2px solid #333;margin-top:2em}}
.row{{display:grid;grid-template-columns:repeat({len(labels)},1fr);gap:20px}}.col{{min-width:0;overflow-x:auto}}.lab{{font-weight:700;font-size:15px;color:#555}}
.chart,.vega-embed{{width:100%}}.q{{font-size:15px;font-weight:600}}.meta{{color:#666}}.err{{color:#b00;white-space:pre-wrap}}
.judge{{background:#eef6ff;border-left:4px solid #3b82f6;padding:6px 10px;margin:6px 0}}.warn{{background:#fff4e5;padding:3px 10px}}
.d{{background:#e6f4ea;padding:1px 8px;border-radius:8px;font-size:14px}}table.sum td{{text-align:left}}details{{margin:4px 0}}</style>
<h1>{escape(" vs ".join(labels))}: wide extracts</h1>{head}<p>{toc}</p>{''.join(secs)}""")
    print(dst.resolve())


if __name__ == "__main__":
    main()

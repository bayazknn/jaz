"""Blind A/B preference page: the user picks the better report per question, to calibrate the judge.

Run from repo root:
  .venv/bin/python playground/15_pref_page.py <a.pkl> <b.pkl> --names default planner_web --rep 0 --out pref_default_vs_planner_web.html
Sides are shuffled per question (fixed seed) and no judge scores, harness names or plans are shown.
The page keeps choices in localStorage and exports JSON (copy or download) that 16_judge_agreement.py reads.
Result (2026-12-11): built for default (meta v1 + insight) vs planner v3 fixed + web cards, holdout rep 0.
"""

import argparse
import json
import pickle
import random
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "analyze"))

from evalcore import ALL_CASES, OUT  # noqa: E402
from render_bits import CSS as STATUS_CSS, answer_html, status_banner  # noqa: E402

CASES = {c.id: c for c in ALL_CASES}
_n = 0


def chart_html(c) -> str:
    global _n
    _n += 1
    spec = json.dumps(c.vega_lite, default=str)
    return (f"<h4>📊 {escape(c.title)}</h4><div id=c{_n} class=chart></div><script>vegaEmbed('#c{_n}', {spec}, {{actions:false}})"
            f".catch(e=>document.getElementById('c{_n}').innerText='chart error: '+e)</script>")


def report_html(r) -> str:
    rep = r and r.get("report")
    if rep is None:
        return "<div class=col><i>no report (the run failed)</i></div>"
    out = [f"<div class=col>{status_banner(rep)}<p>{escape(rep.summary)}</p>"]
    if rep.warnings:
        out.append("<details class=warn><summary>Warnings ({})</summary><ul>{}</ul></details>".format(
            len(rep.warnings), "".join(f"<li>{escape(w)}</li>" for w in rep.warnings)))
    out.append(f"<h4>Answer</h4>{answer_html(rep)}")
    for title, t in rep.extra_tables.items():
        out.append(f"<h4>🧮 {escape(title)} <small>({len(t)} rows)</small></h4>{t.head(15).to_html()}")
    if rep.charts:
        out.append("<details><summary>Charts ({})</summary>{}</details>".format(len(rep.charts), "".join(chart_html(c) for c in rep.charts)))
    out.append("</div>")
    return "".join(out)


def load(p: Path, rep: int) -> dict:
    return {r["id"]: r for r in pickle.loads(p.read_bytes()) if r["rep"] == rep}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--names", nargs=2, default=["a", "b"])
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="pref.html")
    ap.add_argument("--cases", nargs="+", default=None, help="only these case ids")
    x = ap.parse_args()
    runs = {x.names[0]: load(Path(x.a), x.rep), x.names[1]: load(Path(x.b), x.rep)}
    ids = [i for i in runs[x.names[0]] if i in runs[x.names[1]]]
    if x.cases:
        ids = [i for i in ids if i in x.cases]
    rnd = random.Random(x.seed)
    secs, mapping = [], {}
    for k, cid in enumerate(ids, 1):
        left, right = rnd.sample(x.names, 2)
        mapping[cid] = {"A": left, "B": right}
        q = CASES[cid].question
        secs.append(
            f"<section id={cid} data-case={cid}><h2>{k}/{len(ids)} · {escape(q)}</h2>"
            f"<div class=pick>Which report gives you more depth and insight? "
            + "".join(f"<label><input type=radio name={cid} value={v}> {lab}</label>" for v, lab in (("A", "A"), ("B", "B"), ("tie", "tie")))
            + f" <input class=why name={cid}_why placeholder='why (optional, one line)'></div>"
            f"<div class=row><div class=lab>A</div><div class=lab>B</div></div>"
            f"<div class=row>{report_html(runs[left].get(cid))}{report_html(runs[right].get(cid))}</div></section>")
    meta = {"pkls": {x.names[0]: x.a, x.names[1]: x.b}, "rep": x.rep, "mapping": mapping}
    dst = OUT / x.out
    dst.write_text(f"""<!doctype html><meta charset=utf-8><title>Which report is deeper? (blind A/B)</title>
<script src="https://cdn.jsdelivr.net/npm/vega@5"></script><script src="https://cdn.jsdelivr.net/npm/vega-lite@5"></script>
<script src="https://cdn.jsdelivr.net/npm/vega-embed@6"></script>
<style>{STATUS_CSS}body{{font:13px system-ui;margin:1.5em;color:#222}}table{{border-collapse:collapse;margin:.4em 0;font-size:12px}}
td,th{{border:1px solid #ddd;padding:2px 6px;text-align:right}}section{{border-top:2px solid #333;margin-top:2em}}
.row{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}.col{{min-width:0;overflow-x:auto}}.lab{{font-weight:700;font-size:18px;color:#555}}
.pick{{position:sticky;top:0;background:#fffbe6;padding:8px;border:1px solid #f0d000;z-index:2;font-size:14px}}.pick label{{margin-right:14px}}
.why{{width:45%}}.warn{{background:#fff4e5;padding:3px 10px}}#bar{{position:fixed;bottom:0;left:0;right:0;background:#222;color:#fff;padding:8px 16px;z-index:3}}
#bar button{{margin-left:10px}}textarea{{width:100%;height:120px}}.chart,.vega-embed{{width:100%}}</style>
<h1>Blind A/B: which report gives more depth and insight?</h1>
<p>Sides are shuffled per question. Pick A, B or tie (add a one-line reason if you like). Choices are saved in this browser. When done, press <b>Export</b> and paste the JSON back to Claude (or save the downloaded file).</p>
{''.join(secs)}
<div style="height:200px"></div>
<div id=bar><span id=count></span><button onclick="exp()">Export</button><button onclick="dl()">Download JSON</button>
<textarea id=outjson style="display:none"></textarea></div>
<script>
const META = {json.dumps(meta)};
const KEY = 'pref_' + {json.dumps(x.out)};
function collect(){{const res={{}};document.querySelectorAll('section').forEach(s=>{{const c=s.dataset.case;
 const v=(document.querySelector(`input[name="${{c}}"]:checked`)||{{}}).value||null;const w=document.querySelector(`input[name="${{c}}_why"]`).value;
 res[c]={{pick:v, why:w, A:META.mapping[c].A, B:META.mapping[c].B}};}});return res;}}
function save(){{const r=collect();localStorage.setItem(KEY, JSON.stringify(r));
 document.getElementById('count').innerText=Object.values(r).filter(x=>x.pick).length+' / '+Object.keys(r).length+' picked';}}
function load(){{const r=JSON.parse(localStorage.getItem(KEY)||'{{}}');for(const [c,v] of Object.entries(r)){{
 if(v.pick){{const e=document.querySelector(`input[name="${{c}}"][value="${{v.pick}}"]`);if(e)e.checked=true;}}
 const w=document.querySelector(`input[name="${{c}}_why"]`);if(w&&v.why)w.value=v.why;}}save();}}
function payload(){{return JSON.stringify({{meta:META, prefs:collect()}}, null, 1);}}
function exp(){{const t=document.getElementById('outjson');t.style.display='block';t.value=payload();t.select();
 try{{navigator.clipboard.writeText(t.value)}}catch(e){{}}}}
function dl(){{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([payload()],{{type:'application/json'}}));
 a.download='prefs.json';a.click();}}
document.addEventListener('change', save);document.addEventListener('input', save);load();
</script>""")
    print(dst)


if __name__ == "__main__":
    main()

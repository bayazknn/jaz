"""Meta-loop v4: the meta-agent is a headless Claude Code session of THIS repo, resumed after each evaluation.

Run from repo root:
  .venv/bin/python playground/11_meta_claude.py \
      [--seed analyze/playbooks/pb_default.json --seed-skills analyze/skills_default] \
      [--baseline out/improve_v3_20261210_131816/baseline_runs.json] [--run-budget 168] [--model opus]
  .venv/bin/python playground/11_meta_claude.py --resume-loop out/meta_claude_<stamp>   # continue after a crash

Division of labor:
- the Claude Code session (brief: playground/meta/BRIEF.md) owns playground/meta/: it edits the
  playbook + skills library, keeps LEDGER.md, commits each version, and answers each turn with a
  structured action (evaluate | done);
- this driver owns measurement: it validates the committed version (limits, dataset terms, no silent
  card deletion, nothing touched outside playground/meta), runs the Qwen analyst (variant v23) and the
  judge v2 on train cases, writes results to out/meta_claude_<stamp>/evalN/, appends the measured
  numbers to playground/meta/ledger.jsonl (and commits it), then resumes the session with them.
The session never sees holdout cases; 08_holdout_v2.py tests the final version.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
_spec = importlib.util.spec_from_file_location("improve_v3", HERE / "10_improve_v3.py")
v3 = importlib.util.module_from_spec(_spec)
sys.modules["improve_v3"] = v3
_spec.loader.exec_module(v3)
v2 = v3.v2

from evalcore import OUT  # noqa: E402
from playbook import Playbook, load_skill_dir, write_skill_dir  # noqa: E402

META = HERE / "meta"
PB_DIR = META / "playbook"
SKILLS = PB_DIR / "skills"
RETIRED = SKILLS / "retired"
LEDGER_JSONL = META / "ledger.jsonl"
VARIANT = "v23"

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["evaluate", "done"]},
        "version": {"type": "string", "description": "the version label you committed, e.g. v3"},
        "change_summary": {"type": "string", "description": "one or two sentences: what changed and why"},
        "case_ids": {"type": "array", "items": {"type": "string"}, "description": "train case ids; [] = all"},
        "repeat": {"type": "integer", "minimum": 1, "maximum": 3},
    },
    "required": ["action", "version", "change_summary"],
}
ALLOWED_TOOLS = [
    "Read", "Edit", "Write", "Glob", "Grep",
    "Bash(git add:*)", "Bash(git commit:*)", "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)",
    "Bash(git show:*)", "Bash(git mv:*)", "Bash(mkdir:*)", "Bash(mv:*)", "Bash(ls:*)", "Bash(wc:*)", "Bash(head:*)",
    "Bash(.venv/bin/python:*)", "Bash(python3:*)", "Bash(jq:*)",
]
DISALLOWED_TOOLS = ["Bash(git push:*)", "Bash(git reset:*)", "Bash(git checkout:*)", "Bash(git rebase:*)",
                    "Bash(rm:*)", "WebFetch", "WebSearch"]


# ---------- git + workspace ----------

def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def head() -> str:
    return git("rev-parse", "HEAD")


def load_workspace() -> Playbook:
    d = json.loads((PB_DIR / "playbook.json").read_text())
    return Playbook(workflow=d["workflow"], tips=d["tips"], skills=load_skill_dir(SKILLS), rationale=d.get("rationale", []))


def retired_names() -> set[str]:
    return {f.stem for f in RETIRED.glob("*.md")} if RETIRED.exists() else set()


def seed_workspace(seed: Path, seed_skills: Path) -> None:
    if PB_DIR.exists():
        raise SystemExit(f"{PB_DIR} exists; use --resume-loop, or move it away to start fresh")
    pb = Playbook.load(seed)
    cards = load_skill_dir(seed_skills) if seed_skills else pb.skills
    PB_DIR.mkdir(parents=True)
    (PB_DIR / "playbook.json").write_text(json.dumps(
        {"workflow": pb.workflow, "tips": pb.tips, "rationale": [f"v0 = seed {seed.name} + {seed_skills.name}"]}, indent=1))
    write_skill_dir(cards, SKILLS)
    RETIRED.mkdir(parents=True, exist_ok=True)
    (RETIRED / ".keep").write_text("")
    (META / "LEDGER.md").write_text(
        "# Meta-agent ledger\n\nCurrent best: v0 (seed)\n\n"
        f"## v0: seed = {seed.name} + {seed_skills.name}\n- Baseline measured by the driver: see eval0.\n\n"
        "## Harness proposals\n(none yet)\n")
    git("add", "playground/meta")
    git("commit", "-q", "-m", "meta: seed workspace v0 from " + seed.stem, "--", "playground/meta")


# ---------- checks on a version the session committed ----------

def outside_meta_changes(since: str) -> list[str]:
    committed = git("diff", "--name-only", since, "HEAD").splitlines()
    # porcelain lines are "XY path"; do not strip() the output first or the first path loses a character
    raw = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    dirty = [line[3:].split(" -> ")[-1] for line in raw.splitlines() if len(line) > 3]
    return sorted({p for p in committed + dirty if p and not p.startswith("playground/meta/")})


def check_version(prev_active: set[str]) -> tuple[Playbook | None, list[str]]:
    problems = []
    if git("status", "--porcelain", "--", "playground/meta"):
        problems.append("playground/meta has uncommitted changes: commit the version before asking to evaluate")
    try:
        pb = load_workspace()
    except Exception as e:  # noqa: BLE001
        return None, problems + [f"cannot load playground/meta/playbook: {type(e).__name__}: {e}"]
    try:
        v3.validate(pb)
    except ValueError as e:
        problems.append(f"validator: {e}")
    ledger = (META / "LEDGER.md").read_text()
    gone = prev_active - set(pb.skills)
    for name in sorted(gone):
        if name not in retired_names():
            problems.append(f"card {name!r} disappeared: the library is append-only; move it to skills/retired/ "
                            "with a `retired:` reason (or restore it)")
        elif name not in ledger:
            problems.append(f"card {name!r} was retired but LEDGER.md does not name it with the evidence")
    return pb, problems


# ---------- measurement ----------

def measure(pb: Playbook, case_ids: list[str], repeat: int, n: int, out: Path) -> dict:
    d = out / f"eval{n}"
    d.mkdir(parents=True, exist_ok=True)
    runs = v2.run_and_judge(pb.guidance(), pb.skill_dict(), case_ids, repeat, f"{out.name}/eval{n}", variant=VARIANT)
    summ = v2.summarize(runs)
    (d / "summary.json").write_text(json.dumps(summ, indent=1))
    (d / "runs.json").write_text(json.dumps(v2.strip_for_meta(runs), default=str))
    pb.save(d / "playbook.json")
    return summ


KEYS = ("runs", "passed", "mean_steps", "mean_depth", "mean_findings_quality", "mean_redundant_charts",
        "mean_relevance", "mean_chart_fit")


def short(summ: dict) -> dict:
    return {k: summ.get(k) for k in KEYS}


def ledger_append(entry: dict) -> None:
    with LEDGER_JSONL.open("a") as f:
        f.write(json.dumps(entry) + "\n")
    git("add", str(LEDGER_JSONL.relative_to(ROOT)))
    git("commit", "-q", "-m", f"meta: measured {entry['version']} (eval{entry['eval']})", "--", str(LEDGER_JSONL.relative_to(ROOT)))


# ---------- the Claude Code session ----------

def claude(prompt: str, session: str | None, model: str, turn_budget: float, log: Path) -> dict:
    cmd = ["claude", "-p", "--model", model, "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
           "--permission-mode", "acceptEdits", "--max-budget-usd", str(turn_budget),
           "--allowedTools", *ALLOWED_TOOLS, "--disallowedTools", *DISALLOWED_TOOLS]
    if session:
        cmd += ["--resume", session]
    t0 = time.time()
    # lab.py loads .env into os.environ; with ANTHROPIC_API_KEY set, Claude Code bills the platform API key
    # instead of the user's Claude login. Strip it for the session only (the Sonnet judge still needs it).
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    p = subprocess.run(cmd + ["--", prompt], cwd=ROOT, capture_output=True, text=True, timeout=3600, env=env)
    try:
        res = json.loads(p.stdout)
    except json.JSONDecodeError:
        res = {"is_error": True, "result": (p.stdout + p.stderr)[-2000:]}
    with log.open("a") as f:
        f.write(json.dumps({"t": datetime.now().isoformat(timespec="seconds"), "secs": round(time.time() - t0),
                            "prompt": prompt, "session_id": res.get("session_id"), "cost": res.get("total_cost_usd"),
                            "turns": res.get("num_turns"), "is_error": res.get("is_error"),
                            "structured_output": res.get("structured_output"), "result": str(res.get("result"))[:3000],
                            "permission_denials": res.get("permission_denials")}) + "\n")
    print(f"[claude] {round(time.time() - t0)}s, ${res.get('total_cost_usd') or 0:.2f}, turns {res.get('num_turns')}, "
          f"action {(res.get('structured_output') or {}).get('action')}: {(res.get('structured_output') or {}).get('change_summary', '')[:160]}",
          flush=True)
    return res


def table(rows: list[tuple[str, dict]]) -> str:
    head_ = "| version | runs | pass | steps | depth | findings | redundant | relevance | chart |\n|---|---|---|---|---|---|---|---|---|"
    body = "\n".join(f"| {v} | {s['runs']} | {s['passed']} | {s['mean_steps']} | {s['mean_depth']} | {s['mean_findings_quality']} | "
                     f"{s['mean_redundant_charts']} | {s['mean_relevance']} | {s['mean_chart_fit']} |" for v, s in rows)
    return head_ + "\n" + body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default=str(HERE / "analyze/playbooks/pb_default.json"))
    ap.add_argument("--seed-skills", default=str(HERE / "analyze/skills_default"))
    ap.add_argument("--baseline", default=str(OUT / "improve_v3_20261210_131816/baseline_runs.json"),
                    help="runs JSON of the seed on train cases (variant v23, judge v2); '' = measure it")
    ap.add_argument("--run-budget", type=int, default=168)
    ap.add_argument("--max-turns", type=int, default=12, help="session turns (each = one version or a fix)")
    ap.add_argument("--turn-budget", type=float, default=8.0, help="USD cap per session turn")
    ap.add_argument("--model", default="opus")
    ap.add_argument("--resume-loop", help="out/meta_claude_<stamp> dir of an interrupted loop")
    a = ap.parse_args()

    if a.resume_loop:
        out = Path(a.resume_loop).resolve()
        st = json.loads((out / "state.json").read_text())
    else:
        out = OUT / f"meta_claude_{datetime.now():%Y%m%d_%H%M%S}"
        out.mkdir(parents=True)
        seed_workspace(Path(a.seed), Path(a.seed_skills))
        (out / "eval0").mkdir()
        if a.baseline:
            base_runs = json.loads(Path(a.baseline).read_text())
        else:
            pb0 = load_workspace()
            runs = v2.run_and_judge(pb0.guidance(), pb0.skill_dict(), v3.TRAIN, 2, f"{out.name}/eval0", variant=VARIANT)
            base_runs = v2.strip_for_meta(runs)
        base = v2.summarize(base_runs)
        (out / "eval0/summary.json").write_text(json.dumps(base, indent=1))
        (out / "eval0/runs.json").write_text(json.dumps(base_runs, default=str))
        ledger_append({"version": "v0", "eval": 0, "commit": head(), "case_ids": "all", "repeat": 2, **short(base)})
        st = {"session": None, "runs_used": 0, "evals": 0, "turns": 0, "cost": 0.0, "history": [["v0", short(base)]],
              "prev_active": sorted(load_workspace().skills), "pending": None}
    save = lambda: (out / "state.json").write_text(json.dumps(st, indent=1))  # noqa: E731
    save()
    log = out / "claude_turns.jsonl"
    rel = out.relative_to(ROOT)

    prompt = st.get("pending") or (
        "You are the meta-agent of the depth-improvement loop. Read playground/meta/BRIEF.md and follow it; it points "
        "to everything else. The baseline (v0 = the seed playbook, already in playground/meta/playbook/) is measured: "
        f"{rel}/eval0/summary.json and {rel}/eval0/runs.json.\n\n{table(st['history'])}\n\n"
        f"Budget: {a.run_budget - st['runs_used']} analyst runs (a full evaluation = 28). Start by studying the "
        "background and the baseline, then commit your v1 and ask for its evaluation.")

    while st["turns"] < a.max_turns or st.get("to_measure"):
        if st.get("to_measure"):  # resumed between the session's evaluate reply and the measurement
            so = st["to_measure"]
            case_ids, repeat = so["_case_ids"], so["_repeat"]
            pb, problems = check_version(set(st["prev_active"]))
            if problems:
                raise SystemExit(f"cannot resume the pending measurement: {problems}")
            print(f"[driver] resuming pending measurement of {so['version']}", flush=True)
        else:
            st["pending"] = prompt
            save()
            start = head()
            res = claude(prompt, st["session"], a.model, a.turn_budget, log)
            st["turns"] += 1
            st["session"] = res.get("session_id") or st["session"]
            st["cost"] += res.get("total_cost_usd") or 0
            if st["session"]:
                (META / "SESSION").write_text(st["session"] + "\n")
            save()
            so = res.get("structured_output")
            if res.get("is_error") or not so:
                prompt = ("Your last turn ended without a valid structured reply "
                          f"({str(res.get('result'))[:300]!r}). Finish the step you were on, then reply with the structured output.")
                continue
            outside = outside_meta_changes(start)
            if outside:
                prompt = (f"You changed files outside playground/meta/: {outside}. That is out of scope: revert those "
                          "changes (git show / Edit), commit only playground/meta, then reply again.")
                continue
            pb, problems = check_version(set(st["prev_active"]))
            if problems:
                prompt = "The driver rejected this version:\n- " + "\n- ".join(problems) + "\nFix it, commit, and reply again."
                continue
            if so["action"] == "done":
                print(f"[driver] session says done at {so['version']}", flush=True)
                break
            case_ids = [c for c in (so.get("case_ids") or []) if c] or list(v3.TRAIN)
            bad = [c for c in case_ids if c not in v3.TRAIN]
            repeat = max(1, min(int(so.get("repeat") or 2), 3))
            need = len(case_ids) * repeat
            if bad or st["runs_used"] + need > a.run_budget:
                prompt = (f"Cannot evaluate: unknown case ids {bad}" if bad else
                          f"Cannot evaluate: needs {need} runs, {a.run_budget - st['runs_used']} left. Evaluate fewer cases, "
                          "or restore and commit your best measured version and reply done.")
                continue
            st["to_measure"] = {**so, "_case_ids": case_ids, "_repeat": repeat}
            st["pending"] = None
            save()
        need = len(case_ids) * repeat
        n = st["evals"] + 1
        print(f"[driver] eval{n}: {so['version']} on {len(case_ids)}x{repeat} ...", flush=True)
        summ = measure(pb, case_ids, repeat, n, out)
        st["evals"] = n
        st["runs_used"] += need
        st["prev_active"] = sorted(pb.skills)
        label = so["version"] + ("" if len(case_ids) == len(v3.TRAIN) and repeat == 2 else f" (subset {len(case_ids)}x{repeat})")
        st["history"].append([label, short(summ)])
        ledger_append({"version": so["version"], "eval": n, "commit": head(), "case_ids": case_ids if len(case_ids) < len(v3.TRAIN) else "all",
                       "repeat": repeat, "change_summary": so["change_summary"], **short(summ)})
        print(f"[driver] eval{n} {so['version']}: {short(summ)}", flush=True)
        prompt = (f"Evaluation {n} of {so['version']} is done: {rel}/eval{n}/summary.json and runs.json.\n\n"
                  f"{table(st['history'])}\n\nFailed checks: {summ['failed_checks'] or 'none'}. Skill reads: {summ['skill_reads']}.\n"
                  f"Budget left: {a.run_budget - st['runs_used']} runs, {a.max_turns - st['turns']} turns. "
                  "Record the result in the ledger, then continue per the protocol.")
        st["to_measure"] = None
        st["pending"] = None
        save()

    st["pending"] = None
    save()
    pb = load_workspace()
    stamp = out.name.removeprefix("meta_claude_")
    dst = HERE / "analyze/playbooks" / f"pb_meta_{stamp}.json"
    pb.save(dst)
    shutil.copytree(SKILLS, HERE / "analyze/playbooks" / f"skills_meta_{stamp}", dirs_exist_ok=True)
    print(f"\n{table(st['history'])}\n\nfinal playbook: {dst}\nsession: {st['session']}\nsession cost: ${st['cost']:.2f}, "
          f"runs used {st['runs_used']}/{a.run_budget}, turns {st['turns']}\nledger: playground/meta/LEDGER.md", flush=True)


if __name__ == "__main__":
    main()

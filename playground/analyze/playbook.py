"""Playbook v2 = guidance in the prompt (workflow + tips) + a skills library read on demand.

The analyst gets `skills`, an object whose docstring is the catalog (name: when to use). It reads a
card with `skills.read(name)` only when relevant, so the library can grow without growing every
prompt (progressive disclosure). Reads are logged in `skills.reads`.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

SKILLS_DIR = Path(__file__).parent / "skills"
# The anchored default playbook (workflow + tips + skills library) for the analyze node.
DEFAULT_PLAYBOOK = Path(__file__).parent / "playbooks" / "pb_default.json"
DEFAULT_SKILLS_DIR = Path(__file__).parent / "skills_default"  # same cards as markdown (+ retired/)


@dataclass
class SkillCard:
    """A reusable piece of data-science know-how. `when`: one line saying when to use it (shown in
    the catalog). `body`: the how-to, concise and general (any database), read on demand."""

    when: str
    body: str


@dataclass
class Playbook:
    """Guidance for the analyst. `workflow` and `tips` go into its prompt on every step; `skills`
    is the full library after your edits (add, rewrite or remove cards; keys are short kebab-case
    names). `rationale` holds the evidence (not shown to the analyst). Everything must be general:
    no table, column or value names of any specific dataset."""

    workflow: str
    tips: list[str] = field(default_factory=list)
    skills: dict[str, SkillCard] = field(default_factory=dict)
    rationale: list[str] = field(default_factory=list)

    def guidance(self) -> str:
        parts = [f"Workflow:\n{self.workflow.strip()}"]
        if self.tips:
            parts.append("Tips:\n" + "\n".join(f"- {t.strip()}" for t in self.tips))
        if self.skills:
            parts.append("Skills: `skills` is a library of data-science know-how cards (its catalog says "
                         "when each applies). In your first step, read the cards that fit this request "
                         "with `print(skills.read(name))`, and apply them.")
        return "\n\n".join(parts)

    def skill_dict(self) -> dict[str, tuple[str, str]]:
        return {k: (v.when, v.body) for k, v in self.skills.items()}

    # ---- persistence ----
    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=1, ensure_ascii=False))

    @classmethod
    def load(cls, path: Path) -> "Playbook":
        d = json.loads(Path(path).read_text())
        d["skills"] = {k: SkillCard(**v) for k, v in d.get("skills", {}).items()}
        return cls(**d)


def load_skill_dir(d: Path = SKILLS_DIR) -> dict[str, SkillCard]:
    """Cards stored as markdown with a `when:` front-matter line."""
    cards = {}
    for f in sorted(d.glob("*.md")):
        text = f.read_text()
        m = re.match(r"^---\nwhen: (.+?)\n---\n(.*)$", text, re.S)
        if m:
            cards[f.stem] = SkillCard(when=m.group(1).strip(), body=m.group(2).strip())
    return cards


def write_skill_dir(cards: dict[str, SkillCard], d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    for name, c in cards.items():
        (d / f"{name}.md").write_text(f"---\nwhen: {c.when}\n---\n{c.body.strip()}\n")


class _SkillLibraryBase:
    def __init__(self, cards: dict[str, tuple[str, str]]):
        self._cards = dict(cards)
        self.reads: list[str] = []

    def read(self, name: str) -> str:
        """Return the full text of the skill card `name` (see the catalog above)."""
        self.reads.append(name)
        if name not in self._cards:
            return f"No skill named {name!r}. Available: {sorted(self._cards)}"
        when, body = self._cards[name]
        return f"# {name}\nWhen: {when}\n\n{body}"

    def card(self, name: str) -> str | None:
        """The card body without logging a read (for the system's own planner, not the agent)."""
        c = self._cards.get(name)
        return None if c is None else c[1]

    def names(self) -> list[str]:
        """The available skill names."""
        return sorted(self._cards)


def make_library(cards: dict[str, tuple[str, str]]):
    """A library object whose class docstring is the catalog, which is what JAZ shows the agent."""
    catalog = "Data-science skill cards. Read one with `skills.read(name)`:\n" + "\n".join(
        f"  - {name}: {when}" for name, (when, _) in sorted(cards.items()))
    cls = type("SkillLibrary", (_SkillLibraryBase,), {"__doc__": catalog})
    return cls(cards)


def load_default() -> "Playbook":
    """The anchored default playbook: meta v1 + insight-tables card + status/next_step presentation (pb_present,
    2026-12-11). Use with analyst variant "v25". Earlier defaults: playbooks/pb_default_insight_v1.json (v23),
    playbooks/pb_default_meta_v1.json."""
    return Playbook.load(DEFAULT_PLAYBOOK)

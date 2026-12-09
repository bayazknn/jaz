"""Widen a case's fetch SQL: keep its SELECT items, add *every* column of every joined table.

Mimics a fetch step that selects `t1.*, t2.*, ...` instead of only the columns the question names.
Added columns are aliased "Table.Column", so the names stay unique when two tables share a column name
(Name, UnitPrice, ...). Columns the narrow SELECT already takes (`g.Name AS Genre`) are not repeated,
so per-case noise (`mutate`) and checks keep working. BLOB columns (pictures) are skipped.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import replace
from functools import cache
from pathlib import Path

SKIP_COLS = {"Picture", "Photo"}


@cache
def _columns(db: str, table: str) -> tuple[str, ...]:
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
        rows = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    return tuple(r[1] for r in rows if r[1] not in SKIP_COLS and (r[2] or "").upper() != "BLOB")


def _split_top(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return out + [cur.strip()] if cur.strip() else out


def widen(sql: str, db: Path) -> str:
    m = re.search(r"\bSELECT\b(.*?)\bFROM\b(.*)$", sql, re.S | re.I)
    if not m:
        return sql
    select, rest = m.group(1), m.group(2)
    taken = set()
    for item in _split_top(select):
        mm = re.match(r"^(\w+)\.(\w+)(\s+AS\s+\w+)?$", item.strip(), re.I)
        if mm:
            taken.add((mm.group(1), mm.group(2)))
    tables = re.findall(r'(?:\bFROM|\bJOIN)\s+("[^"]+"|\w+)\s+(?:AS\s+)?(?!ON\b|WHERE\b|JOIN\b)(\w+)', "FROM" + rest, re.I)
    extra = []
    for table, alias in tables:
        t = table.strip('"')
        for col in _columns(str(db), t):
            if (alias, col) not in taken:
                extra.append(f'{alias}."{col}" AS "{t.replace(" ", "")}.{col}"')
    if not extra:
        return sql
    return f"SELECT{select.rstrip()},\n  " + ",\n  ".join(extra) + f"\nFROM{rest}"


def widen_cases(cases: list, db: Path) -> list:
    return [replace(c, id=f"{c.id}_wide", sql=widen(c.sql, db)) for c in cases]

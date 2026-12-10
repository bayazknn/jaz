"""Fetch→analyze contract, analyze side: a deterministic profile of the extract, put in the prompt.

It replaces most of the analyst's inspect step (dtypes, nulls, ranges, keys) and lists the dimensions
and dates the data offers, which is where extra analytical angles come from.
"""

from __future__ import annotations

import itertools
import re

import pandas as pd

_ID = re.compile(r"(?:^|[._ ])?(?:id|key|code|no)$|Id$|ID$", re.I)
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _numeric_text(s: pd.Series) -> bool:
    sample = s.dropna().astype(str).head(500)
    if not len(sample):
        return False
    cleaned = sample.str.replace(r"[$€£,%\s]", "", regex=True)
    return pd.to_numeric(cleaned, errors="coerce").notna().mean() > 0.9 and (sample != cleaned).any()


def _role(s: pd.Series, n: int) -> str:
    name = str(s.name)
    nu = s.nunique(dropna=True)
    if pd.api.types.is_datetime64_any_dtype(s):
        return "date"
    if s.dtype == object or pd.api.types.is_string_dtype(s):
        sample = s.dropna().astype(str).head(200)
        if len(sample) and sample.str.match(_ISO).mean() > 0.9:
            return "date (text)"
        if _numeric_text(s):
            return "measure (numbers stored as text with symbols: clean before use)"
        if _ID.search(name) and nu > 50:
            return "id"
        return "dimension" if nu <= max(60, 0.02 * n) else "text"
    if pd.api.types.is_numeric_dtype(s):
        if _ID.search(name):
            return "id" if nu > 60 else "id (low-card: treat as dimension)"
        if pd.api.types.is_integer_dtype(s) and nu <= 12:
            return "measure / small-int (could be a dimension)"
        return "measure"
    return "other"


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:,.4g}"
    t = str(v)
    return t if len(t) <= 28 else t[:25] + "…"


def row_key_candidates(df: pd.DataFrame, max_pairs: int = 40) -> list[str]:
    n = len(df)
    if n == 0:
        return []
    idish = [c for c in df.columns if _ID.search(str(c)) or df[c].nunique() > 0.5 * n][:12]
    out = [c for c in idish if df[c].is_unique and df[c].notna().all()]
    if out:
        return out[:3]
    # a near-unique id: a few repeated values are most likely duplicate copies of a row
    for c in sorted(idish, key=lambda c: -df[c].nunique()):
        extra = int(df[c].duplicated().sum())
        if 0 < extra < 0.1 * n and df[c].notna().all():
            full = int(df.duplicated().sum())
            how = "all exact copies" if full == extra else f"{full:,} exact copies, the rest differ only in formatting?"
            return [f"{c} is unique except {extra:,} repeated values ({how}): likely duplicate copies; "
                    f"inspect a few, then de-duplicate on {c}"]
    for a, b in itertools.islice(itertools.combinations(idish, 2), max_pairs):
        if not df.duplicated([a, b]).any():
            out.append(f"{a} + {b}")
            if len(out) >= 2:
                break
    return out


def profile(df: pd.DataFrame) -> str:
    n = len(df)
    if n == 0:
        return "The extract is EMPTY (0 rows). Columns: " + ", ".join(map(str, df.columns))
    lines = [f"{n:,} rows × {df.shape[1]} columns. Row key: "
             + (", ".join(row_key_candidates(df)) or "NONE found: identical rows may be distinct records; do not de-duplicate blindly")]
    groups: dict[str, list[str]] = {}
    bare = {}
    for c in df.columns:
        bare.setdefault(str(c).rsplit(".", 1)[-1], []).append(c)
    same = {}
    for cols in bare.values():
        for other in cols[1:]:
            if df[other].equals(df[cols[0]]):
                same[other] = cols[0]
    if same:
        lines.append("Duplicate columns (identical values, ignore): " + ", ".join(f"`{a}` = `{b}`" for a, b in same.items()))
    for c in df.columns:
        if c in same:
            continue
        s = df[c]
        role = _role(s, n)
        nu, nulls = s.nunique(dropna=True), int(s.isna().sum())
        null_txt = f", {nulls:,} null" if nulls else ""
        if role.startswith("date"):
            d = pd.to_datetime(s, errors="coerce", format="mixed")
            bad = int(d.isna().sum()) - nulls
            desc = f"{d.min():%Y-%m-%d} → {d.max():%Y-%m-%d}" + (f", {bad} unparseable" if bad > 0 else "")
        elif role.startswith("measure"):
            x = pd.to_numeric(s, errors="coerce")
            desc = f"min {_fmt(x.min())}, median {_fmt(x.median())}, max {_fmt(x.max())}"
            if x.isna().sum() > nulls:
                desc += f", {int(x.isna().sum()) - nulls} non-numeric"
        elif role in ("dimension",) or role.startswith("id (low"):
            top = s.value_counts().head(4)
            desc = f"{nu} values, top: " + ", ".join(f"{_fmt(k)} ({v:,})" for k, v in top.items())
        else:
            desc = f"{nu:,} distinct"
        groups.setdefault(role.split(" ")[0], []).append(f"  - `{c}` [{s.dtype}] {desc}{null_txt}")
    order = ["date", "dimension", "measure", "id", "text", "other"]
    names = {"date": "Dates (trend / period angles)", "dimension": "Dimensions (segment / mix angles)",
             "measure": "Measures", "id": "Ids (counting, keys)", "text": "Free text / high-cardinality", "other": "Other"}
    for g in order:
        if g in groups:
            lines.append(names[g] + ":")
            lines.extend(groups[g])
    return "\n".join(lines)

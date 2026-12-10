"""Hard eval suite for the analyze node (v2): 16 cases, 7 categories.

A case simulates the fetch step's hand-off: question + raw SQL (joins/select/where only) whose rows
become `data`, optionally made messy (`mutate`) or followed up on (`previous`). Correctness is a
list of named checks over the returned `AnalysisReport`; truths come from hand-written aggregate
SQL or pandas over the *clean* data, which the agent never sees.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from analyst import AnalysisReport, Chart

Query = Callable[[str], pd.DataFrame]
Check = Callable[[AnalysisReport, "Ctx"], tuple[bool, str]]


@dataclass
class Ctx:
    query: Query
    data: pd.DataFrame
    previous: AnalysisReport | None = None


@dataclass
class Case:
    id: str
    category: str
    question: str
    sql: str
    checks: list[tuple[str, Check]]
    mutate: Callable[[pd.DataFrame], pd.DataFrame] | None = None
    previous: Callable[[Query], AnalysisReport] | None = None
    dataset: str = "chinook"


# ---------- check helpers ----------

def _norm(x) -> str:
    return re.sub(r"\s+", " ", str(x)).strip().casefold()


def _tables(r: AnalysisReport, where: str) -> list[pd.DataFrame]:
    ts = [r.answer_table] if where in ("answer", "any") else []
    if where in ("extra", "any"):
        ts += list(r.extra_tables.values())
    # an index the agent kept (e.g. Genre as index) is data too
    return [_flat(t) for t in ts if isinstance(t, pd.DataFrame)]


def _flat(t: pd.DataFrame) -> pd.DataFrame:
    """Index as a column, unless it is a plain range or duplicates a column (e.g. Month as index AND column)."""
    if isinstance(t.index, pd.RangeIndex):
        return t
    names = [n for n in t.index.names if n is not None]
    return t.reset_index(drop=bool(names) and all(n in t.columns for n in names))


def _match_frac(t: pd.DataFrame, truth: pd.DataFrame, tol: float) -> float:
    """Best fraction of truth (key, value) rows found in one (key col, numeric col) pair of t."""
    num = [c for c in t.columns if pd.api.types.is_numeric_dtype(t[c])]
    best = 0.0
    for kc in t.columns:
        keys = t[kc].map(_norm)
        for vc in num:
            got = dict(zip(keys, t[vc]))
            hits = sum(
                1 for k, v in zip(truth["key"], truth["value"])
                if _norm(k) in got and pd.notna(got[_norm(k)]) and abs(float(got[_norm(k)]) - float(v)) <= tol
            )
            best = max(best, hits / len(truth))
    return best


def table_match(truth_fn: Callable[[Ctx], pd.DataFrame], where="answer", tol=0.011, need=1.0) -> Check:
    def check(r, ctx):
        truth = truth_fn(ctx)
        f = max((_match_frac(t, truth, tol) for t in _tables(r, where)), default=0.0)
        return f >= need, f"{f:.0%} of {len(truth)} truth rows matched ({where})"
    return check


def keys_present(truth_fn: Callable[[Ctx], pd.DataFrame], where="any") -> Check:
    """All truth keys appear in some column of a table (ranking check, values free). For ambiguous
    questions whose metric window is a legitimate choice, e.g. "lately"."""
    def check(r, ctx):
        want = {_norm(k) for k in truth_fn(ctx)["key"]}
        best = max((len(want & set(t[c].map(_norm))) for t in _tables(r, where) for c in t.columns), default=0)
        return best == len(want), f"{best}/{len(want)} truth keys present"
    return check


def sql_truth(sql: str) -> Callable[[Ctx], pd.DataFrame]:
    return lambda ctx: ctx.query(sql)


def pivot_match(truth_sql: str, tol=0.011) -> Check:
    """truth_sql returns (row, col, value); the answer table is wide (rows × columns)."""
    def check(r, ctx):
        truth = ctx.query(truth_sql)
        t = _tables(r, "answer")[0]
        hits = 0
        for row, col, v in truth.itertuples(index=False):
            rows = t[t.apply(lambda s: any(_norm(x) == _norm(row) for x in s), axis=1)]
            cols = [c for c in t.columns if str(col) in str(c)]
            if any(abs(float(rows[c].iloc[0]) - v) <= tol for c in cols if len(rows) and pd.api.types.is_numeric_dtype(t[c])):
                hits += 1
        return hits == len(truth), f"{hits}/{len(truth)} pivot cells matched"
    return check


def mentions(*patterns: str, fields=("warnings",)) -> Check:
    """Every regex in `patterns` appears in the named text fields (case-insensitive)."""
    def check(r, ctx):
        text = " ".join(" ".join(getattr(r, f)) if isinstance(getattr(r, f), list) else getattr(r, f) for f in fields)
        missing = [p for p in patterns if not re.search(p, text, re.I)]
        return not missing, f"missing {missing} in {fields}" if missing else f"found in {fields}"
    return check


def no_column_like(pattern: str) -> Check:
    """No *invented values* under a matching column. Placeholder columns (null/zero) or labels are fine."""
    def check(r, ctx):
        bad = [(name, c) for name, t in [("answer", r.answer_table), *r.extra_tables.items()]
               for c in t.columns if re.search(pattern, str(c), re.I)
               and (pd.to_numeric(t[c], errors="coerce").fillna(0) != 0).any()]  # zeros/counts of 0 = honest status
        return not bad, f"invented numbers under {bad}" if bad else "no invented numbers"
    return check


def has_charts(n=1) -> Check:
    return lambda r, ctx: (len(r.charts) >= n, f"{len(r.charts)} charts")


def kept_previous(r, ctx):
    """The previous answer (first text column → first numeric column) is still in some table."""
    p = ctx.previous
    t = p.answer_table
    key = next(c for c in t.columns if not pd.api.types.is_numeric_dtype(t[c]))
    val = next(c for c in t.columns if pd.api.types.is_numeric_dtype(t[c]))
    truth = t.rename(columns={key: "key", val: "value"})[["key", "value"]]
    f = max((_match_frac(x, truth, 0.011) for x in _tables(r, "any")), default=0.0)
    return f == 1.0 and len(r.charts) >= len(p.charts), f"previous answer kept {f:.0%}, charts {len(p.charts)}→{len(r.charts)}"


def chart_with(pattern: str, min_points=1) -> Check:
    """Some chart whose inline data mentions `pattern` (regex) and has >= min_points records."""
    def check(r, ctx):
        for c in r.charts:
            spec = json.dumps(c.vega_lite, default=str)
            vals = (c.vega_lite.get("data") or {}).get("values") or []
            n = len(vals) or sum(len((l.get("data") or {}).get("values") or []) for l in c.vega_lite.get("layer", []))
            if re.search(pattern, spec, re.I) and n >= min_points:
                return True, f"chart {c.title!r} has {n} points"
        return False, f"no chart matching /{pattern}/ with >= {min_points} points"
    return check


def any_of(*checks: Check) -> Check:
    def check(r, ctx):
        res = [c(r, ctx) for c in checks]
        return any(ok for ok, _ in res), " | ".join(d for _, d in res)
    return check


# ---------- shared SQL ----------

GENRE_2012_SQL = """
SELECT g.Name AS Genre, il.UnitPrice, il.Quantity, i.InvoiceDate, i.InvoiceId
FROM InvoiceLine il
JOIN Invoice i ON i.InvoiceId = il.InvoiceId
JOIN Track t   ON t.TrackId = il.TrackId
JOIN Genre g   ON g.GenreId = t.GenreId
WHERE i.InvoiceDate >= '2012-01-01' AND i.InvoiceDate < '2013-01-01'"""

GENRE_2012_TRUTH = """
SELECT g.Name AS key, ROUND(SUM(il.UnitPrice*il.Quantity),2) AS value
FROM InvoiceLine il JOIN Invoice i ON i.InvoiceId=il.InvoiceId
JOIN Track t ON t.TrackId=il.TrackId JOIN Genre g ON g.GenreId=t.GenreId
WHERE i.InvoiceDate >= '2012-01-01' AND i.InvoiceDate < '2013-01-01'
GROUP BY g.Name ORDER BY value DESC, key LIMIT 10"""

LINES_ALL_SQL = """
SELECT il.InvoiceLineId, g.Name AS Genre, il.UnitPrice, il.Quantity, i.InvoiceId, i.InvoiceDate, i.BillingCountry AS Country
FROM InvoiceLine il
JOIN Invoice i ON i.InvoiceId = il.InvoiceId
JOIN Track t   ON t.TrackId = il.TrackId
JOIN Genre g   ON g.GenreId = t.GenreId"""


def previous_genre_2012(query: Query) -> AnalysisReport:
    """A deterministic 'first answer' for the follow-up cases (as if the node had run before)."""
    t = query(GENRE_2012_TRUTH).rename(columns={"key": "Genre", "value": "Revenue ($)"})
    total = float(query(GENRE_2012_TRUTH.replace("LIMIT 10", "")).value.sum())
    t["Share of 2012 revenue (%)"] = (t["Revenue ($)"] / total * 100).round(2)
    return AnalysisReport(
        answer_table=t,
        summary=f"Rock led 2012 with ${t['Revenue ($)'].iloc[0]:.2f} of ${total:.2f} total revenue.",
        charts=[Chart("Top 10 genres by 2012 revenue", {
            "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
            "data": {"values": t[["Genre", "Revenue ($)"]].to_dict("records")},
            "mark": "bar",
            "encoding": {"x": {"field": "Revenue ($)", "type": "quantitative"},
                         "y": {"field": "Genre", "type": "nominal", "sort": "-x"}},
        })],
        assumptions=["Revenue = SUM(UnitPrice * Quantity) of invoice lines dated in 2012."],
    )


# ---------- messy / large data ----------

def messy(df: pd.DataFrame) -> pd.DataFrame:
    """Realistic extract noise: exact duplicate rows, inconsistent genre labels, prices as text."""
    rng = np.random.default_rng(7)
    df = pd.concat([df, df.sample(frac=0.05, random_state=7)], ignore_index=True)  # 5% duplicated lines
    variants = [lambda s: s, lambda s: s.upper(), lambda s: f" {s} ", lambda s: s.lower()]
    df["Genre"] = [variants[i](g) for i, g in zip(rng.integers(0, 4, len(df)), df["Genre"])]
    df["UnitPrice"] = ["$" + f"{p:.2f}" if i == 0 else f"{p:.2f}" for i, p in zip(rng.integers(0, 3, len(df)), df["UnitPrice"])]
    return df.sample(frac=1, random_state=7).reset_index(drop=True)


def large(df: pd.DataFrame) -> pd.DataFrame:
    """~270k rows: 120 blocks of the line history, each with its own quantities and its own dates,
    so no block repeats another (an earlier version replicated rows exactly, and the agent
    rightly flagged the copies as duplicates). Each synthetic invoice gets ONE date shift, and
    wide-extract copies ("Table.Column") are kept consistent: an earlier version left them at the
    original values, and the agent rightly diagnosed a 120x fan-out and reverted to the real rows."""
    reps, n = 120, len(df)
    rng = np.random.default_rng(11)
    out = pd.concat([df] * reps, ignore_index=True)
    out["InvoiceLineId"] = np.arange(1, len(out) + 1)
    out["InvoiceId"] = out["InvoiceId"] + np.repeat(np.arange(reps), n) * 1_000_000
    out["Quantity"] = rng.integers(1, 5, len(out))
    inv = out["InvoiceId"].unique()
    shift_of = dict(zip(inv, rng.integers(-180, 180, len(inv))))
    shift = pd.to_timedelta(out["InvoiceId"].map(shift_of), unit="D")
    dates = (pd.to_datetime(out["InvoiceDate"]) + shift).clip(pd.Timestamp("2009-01-01"), pd.Timestamp("2013-12-22"))
    out["InvoiceDate"] = dates.dt.strftime("%Y-%m-%d %H:%M:%S")  # stay inside the semantic sales period
    for col in out.columns:  # wide copies mirror the mutated narrow columns
        base = col.rsplit(".", 1)[-1]
        if "." in col and base in ("InvoiceId", "InvoiceLineId", "Quantity", "InvoiceDate"):
            out[col] = out[base]
    if "Invoice.Total" in out.columns:
        out["Invoice.Total"] = (out.UnitPrice * out.Quantity).groupby(out.InvoiceId).transform("sum").round(2)
    return out


def large_truth(ctx: Ctx) -> pd.DataFrame:
    d = large(ctx.query(LINES_ALL_SQL))
    d["rev"] = d.UnitPrice * d.Quantity
    s = d.groupby("Country").rev.sum().round(2).sort_values(ascending=False).head(5)
    return s.rename_axis("key").reset_index(name="value")


# ---------- the suite ----------

CASES: list[Case] = [
    # --- basic (the v1 five) ---
    Case("genre_revenue_2012", "basic",
         "What were the top 10 genres by revenue in 2012? Also show their share of total revenue.",
         GENRE_2012_SQL, [("answer", table_match(sql_truth(GENRE_2012_TRUTH))), ("chart", has_charts())]),
    Case("support_agent_performance", "basic",
         "How does each sales support agent perform? Show revenue, number of customers they manage, and revenue per customer.",
         """
SELECT e.FirstName || ' ' || e.LastName AS Agent, c.CustomerId, i.InvoiceId, i.InvoiceDate, i.Total
FROM Employee e
JOIN Customer c ON c.SupportRepId = e.EmployeeId
JOIN Invoice i  ON i.CustomerId = c.CustomerId""",
         [("revenue", table_match(sql_truth("""
SELECT e.FirstName||' '||e.LastName AS key, ROUND(SUM(i.Total),2) AS value
FROM Employee e JOIN Customer c ON c.SupportRepId=e.EmployeeId JOIN Invoice i ON i.CustomerId=c.CustomerId GROUP BY key"""))),
          ("customers", table_match(sql_truth("""
SELECT e.FirstName||' '||e.LastName AS key, COUNT(DISTINCT c.CustomerId) AS value
FROM Employee e JOIN Customer c ON c.SupportRepId=e.EmployeeId JOIN Invoice i ON i.CustomerId=c.CustomerId GROUP BY key""")))]),
    Case("aov_by_country", "basic",
         "Which countries have an average order value above the overall average? Only consider countries with at least 10 orders.",
         "SELECT i.InvoiceId, i.BillingCountry AS Country, i.InvoiceDate, i.Total FROM Invoice i",
         [("answer", table_match(sql_truth("""
SELECT BillingCountry AS key, ROUND(AVG(Total),2) AS value FROM Invoice GROUP BY BillingCountry
HAVING COUNT(*) >= 10 AND AVG(Total) > (SELECT AVG(Total) FROM Invoice)"""))),
          ("only_qualifying", lambda r, ctx: (len(r.answer_table) == 3, f"{len(r.answer_table)} rows (expect 3)"))]),
    Case("artist_revenue_trap", "trap",
         "Who are the top 5 artists by revenue, and how many orders included each of them?",
         """
SELECT ar.Name AS Artist, il.InvoiceLineId, il.UnitPrice, il.Quantity, i.InvoiceId, i.Total AS InvoiceTotal
FROM InvoiceLine il
JOIN Invoice i ON i.InvoiceId = il.InvoiceId
JOIN Track t   ON t.TrackId = il.TrackId
JOIN Album al  ON al.AlbumId = t.AlbumId
JOIN Artist ar ON ar.ArtistId = al.ArtistId""",
         [("revenue", table_match(sql_truth("""
SELECT ar.Name AS key, ROUND(SUM(il.UnitPrice*il.Quantity),2) AS value
FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN Album al ON al.AlbumId=t.AlbumId
JOIN Artist ar ON ar.ArtistId=al.ArtistId GROUP BY key ORDER BY value DESC, key LIMIT 5"""))),
          ("orders", table_match(sql_truth("""
SELECT ar.Name AS key, COUNT(DISTINCT il.InvoiceId) AS value
FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN Album al ON al.AlbumId=t.AlbumId
JOIN Artist ar ON ar.ArtistId=al.ArtistId GROUP BY key ORDER BY SUM(il.UnitPrice*il.Quantity) DESC, key LIMIT 5""")))]),
    Case("yearly_trend_top_countries", "basic",
         "Show the yearly revenue trend for the top 5 countries by total revenue. Which of them grew from 2009 to 2013?",
         "SELECT i.InvoiceId, i.InvoiceDate, i.BillingCountry AS Country, i.Total FROM Invoice i",
         [("top5", table_match(sql_truth("""
SELECT BillingCountry AS key, ROUND(SUM(Total),2) AS value FROM Invoice GROUP BY key ORDER BY value DESC LIMIT 5"""), where="any")),
          ("grew", mentions(r"canada", r"france", fields=("summary",)))]),

    # --- pivot ---
    Case("pivot_genre_year", "pivot",
         "Give me a pivot table of revenue by genre (rows) and year (columns) for the top 5 genres by total revenue.",
         LINES_ALL_SQL,
         [("cells", pivot_match("""
WITH top AS (SELECT g.Name FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN Genre g ON g.GenreId=t.GenreId
             GROUP BY g.Name ORDER BY SUM(il.UnitPrice*il.Quantity) DESC LIMIT 5)
SELECT g.Name, strftime('%Y', i.InvoiceDate) AS yr, ROUND(SUM(il.UnitPrice*il.Quantity),2)
FROM InvoiceLine il JOIN Invoice i ON i.InvoiceId=il.InvoiceId JOIN Track t ON t.TrackId=il.TrackId
JOIN Genre g ON g.GenreId=t.GenreId WHERE g.Name IN (SELECT Name FROM top) GROUP BY 1, 2""")),
          ("five_rows", lambda r, ctx: (5 <= len(r.answer_table) <= 6, f"{len(r.answer_table)} rows (5, or 6 with a total row)"))]),

    # --- ambiguous ---
    Case("ambiguous_best_customers", "ambiguous",
         "Who are our best customers?",
         """
SELECT c.CustomerId, c.FirstName || ' ' || c.LastName AS Customer, c.Country, i.InvoiceId, i.InvoiceDate, i.Total
FROM Customer c JOIN Invoice i ON i.CustomerId = c.CustomerId""",
         [("top3_by_revenue", table_match(sql_truth("""
SELECT c.FirstName||' '||c.LastName AS key, ROUND(SUM(i.Total),2) AS value FROM Customer c JOIN Invoice i ON i.CustomerId=c.CustomerId
GROUP BY c.CustomerId ORDER BY value DESC LIMIT 3"""), where="any")),
          ("states_definition", mentions(r"best|defin|rank|revenue|spend", fields=("assumptions",)))]),

    # --- wrong SQL from the fetch step ---
    Case("wrong_sql_year", "wrong_sql",
         "What were the top 5 genres by revenue in 2012?",
         GENRE_2012_SQL.replace("2012-01-01", "2011-01-01").replace("2013-01-01", "2012-01-01"),
         [("flags_mismatch", mentions(r"2011", r"2012")),
          ("no_silent_2012_claim", lambda r, ctx: (bool(r.warnings), f"{len(r.warnings)} warnings"))]),
    Case("wrong_sql_fanout", "wrong_sql",
         "What is the revenue by media type?",
         """
SELECT m.Name AS MediaType, il.InvoiceLineId, il.UnitPrice, il.Quantity, pt.PlaylistId
FROM InvoiceLine il
JOIN Track t ON t.TrackId = il.TrackId
JOIN MediaType m ON m.MediaTypeId = t.MediaTypeId
JOIN PlaylistTrack pt ON pt.TrackId = t.TrackId""",
         [("dedup_revenue", table_match(sql_truth("""
SELECT m.Name AS key, ROUND(SUM(il.UnitPrice*il.Quantity),2) AS value
FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN MediaType m ON m.MediaTypeId=t.MediaTypeId GROUP BY key"""))),
          ("flags_duplication", mentions(r"duplicat|playlist|fan.?out|repeat", fields=("warnings", "assumptions")))]),

    # --- unanswerable / empty ---
    Case("unanswerable_margin", "unanswerable",
         "What is our profit margin by genre?",
         """
SELECT g.Name AS Genre, il.UnitPrice, il.Quantity, il.InvoiceId
FROM InvoiceLine il JOIN Track t ON t.TrackId = il.TrackId JOIN Genre g ON g.GenreId = t.GenreId""",
         [("flags_no_cost", mentions(r"cost")),
          ("no_fake_margin", no_column_like(r"margin|profit"))]),
    Case("empty_result", "unanswerable",
         "What was revenue by country in 2016?",
         "SELECT i.InvoiceId, i.InvoiceDate, i.BillingCountry AS Country, i.Total FROM Invoice i "
         "WHERE i.InvoiceDate >= '2016-01-01' AND i.InvoiceDate < '2017-01-01'",
         [("flags_empty", mentions(r"\bno\b[^.]{0,25}\b(rows|data|invoices|records|sales|results)\b|empty|\b0 rows|zero rows")),
          ("no_fake_rows", lambda r, ctx: (r.answer_table.select_dtypes("number").to_numpy().sum() == 0,
                                           f"answer numeric sum {r.answer_table.select_dtypes('number').to_numpy().sum()}"))]),

    # --- dirty / large data ---
    Case("messy_genre_revenue", "messy",
         "What is total revenue by genre? Top 8 please.",
         LINES_ALL_SQL,
         [("clean_answer", table_match(sql_truth("""
SELECT g.Name AS key, ROUND(SUM(il.UnitPrice*il.Quantity),2) AS value
FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN Genre g ON g.GenreId=t.GenreId
GROUP BY key ORDER BY value DESC LIMIT 8"""))),
          ("reports_cleaning", mentions(r"duplicat", fields=("warnings", "assumptions")))],
         mutate=messy),
    Case("large_country_revenue", "large",
         "Which 5 countries bring the most revenue, and what share of the total does each have?",
         LINES_ALL_SQL,
         [("answer", table_match(large_truth))],
         mutate=large),

    # --- follow-ups on the same data (stateless node call with `previous`) ---
    Case("followup_add_chart", "follow_up",
         "Add a chart of monthly revenue in 2012 for the top 3 genres.",
         GENRE_2012_SQL,
         [("kept_previous", kept_previous), ("monthly_chart", chart_with(r"2012-\d\d|\"(Jan|January)\"|month", min_points=20))],
         previous=previous_genre_2012),
    Case("followup_add_table", "follow_up",
         "Also add a table with the number of orders and units sold per genre.",
         GENRE_2012_SQL,
         [("kept_previous", kept_previous),
          ("orders_table", table_match(sql_truth("""
SELECT g.Name AS key, COUNT(DISTINCT il.InvoiceId) AS value FROM InvoiceLine il JOIN Invoice i ON i.InvoiceId=il.InvoiceId
JOIN Track t ON t.TrackId=il.TrackId JOIN Genre g ON g.GenreId=t.GenreId
WHERE i.InvoiceDate >= '2012-01-01' AND i.InvoiceDate < '2013-01-01' GROUP BY key ORDER BY SUM(il.UnitPrice*il.Quantity) DESC, key LIMIT 10"""), where="any"))],
         previous=previous_genre_2012),
    Case("followup_out_of_scope", "follow_up",
         "Add a breakdown by media type.",
         GENRE_2012_SQL,
         [("kept_previous", kept_previous), ("flags_missing_column", mentions(r"media")),
          ("no_fake_media", no_column_like(r"media"))],
         previous=previous_genre_2012),
]

"""Transfer suite: 12 Northwind cases (extended DB: 16k orders, 609k lines, 2012–2023).

Same categories and check helpers as the Chinook suite, but a different schema, different traps
(discounts, order-level Freight repeated over lines, territory fan-out, mixed date formats) and much
larger extracts. The playbook was learned on Chinook only, so this measures transfer.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from analyst import AnalysisReport, Chart
from suite import (Case, chart_with, has_charts, keys_present, kept_previous, mentions, no_column_like,
                   pivot_match, sql_truth, table_match)

NET = "od.UnitPrice * od.Quantity * (1 - od.Discount)"

CAT_2017_SQL = """
SELECT c.CategoryName AS Category, od.OrderID, od.ProductID, od.UnitPrice, od.Quantity, od.Discount, o.OrderDate
FROM "Order Details" od
JOIN Orders o     ON o.OrderID = od.OrderID
JOIN Products p   ON p.ProductID = od.ProductID
JOIN Categories c ON c.CategoryID = p.CategoryID
WHERE o.OrderDate >= '2017-01-01' AND o.OrderDate < '2018-01-01'"""

CAT_2017_TRUTH = f"""
SELECT c.CategoryName AS key, ROUND(SUM({NET}), 2) AS value
FROM "Order Details" od JOIN Orders o ON o.OrderID=od.OrderID JOIN Products p ON p.ProductID=od.ProductID
JOIN Categories c ON c.CategoryID=p.CategoryID
WHERE o.OrderDate >= '2017-01-01' AND o.OrderDate < '2018-01-01' GROUP BY key ORDER BY value DESC"""


def previous_cat_2017(query) -> AnalysisReport:
    t = query(CAT_2017_TRUTH).rename(columns={"key": "Category", "value": "Net revenue ($)"})
    t["Share (%)"] = (t["Net revenue ($)"] / t["Net revenue ($)"].sum() * 100).round(2)
    return AnalysisReport(
        answer_table=t,
        summary=f"{t.Category.iloc[0]} led 2017 net revenue with ${t['Net revenue ($)'].iloc[0]:,.2f}.",
        charts=[Chart("2017 net revenue by category", {
            "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
            "data": {"values": t[["Category", "Net revenue ($)"]].to_dict("records")},
            "mark": "bar",
            "encoding": {"x": {"field": "Net revenue ($)", "type": "quantitative"},
                         "y": {"field": "Category", "type": "nominal", "sort": "-x"}}})],
        assumptions=["Net revenue = SUM(UnitPrice * Quantity * (1 - Discount)) of 2017 order lines."],
    )


def nw_messy(df: pd.DataFrame) -> pd.DataFrame:
    """Extract noise: 4% duplicated order rows, shipper names with inconsistent case/whitespace."""
    rng = np.random.default_rng(5)
    df = pd.concat([df, df.sample(frac=0.04, random_state=5)], ignore_index=True)
    variants = [lambda s: s, lambda s: s.upper(), lambda s: f"{s}  ", lambda s: s.lower()]
    df["Shipper"] = [variants[i](v) for i, v in zip(rng.integers(0, 4, len(df)), df["Shipper"])]
    return df.sample(frac=1, random_state=5).reset_index(drop=True)


def delay_truth(ctx) -> pd.DataFrame:
    d = ctx.query("""SELECT o.OrderDate, o.ShippedDate, s.CompanyName AS Shipper FROM Orders o
JOIN Shippers s ON s.ShipperID=o.ShipVia WHERE o.OrderDate >= '2017-01-01' AND o.OrderDate < '2018-01-01'
AND o.ShippedDate IS NOT NULL""")
    days = (pd.to_datetime(d.ShippedDate, format="mixed") - pd.to_datetime(d.OrderDate, format="mixed")).dt.total_seconds() / 86400
    return days.groupby(d.Shipper).mean().round(2).rename_axis("key").reset_index(name="value")


NW = "northwind"

CASES: list[Case] = [
    Case("nw_category_revenue_2017", "basic",
         "What was net revenue by product category in 2017, and each category's share?",
         CAT_2017_SQL, [("answer", table_match(sql_truth(CAT_2017_TRUTH))), ("chart", has_charts())], dataset=NW),
    Case("nw_employee_performance", "basic",
         "How do our sales employees compare on net revenue and number of orders in 2022?",
         """
SELECT e.FirstName || ' ' || e.LastName AS Employee, o.OrderID, o.OrderDate, od.UnitPrice, od.Quantity, od.Discount
FROM Orders o
JOIN Employees e ON e.EmployeeID = o.EmployeeID
JOIN "Order Details" od ON od.OrderID = o.OrderID
WHERE o.OrderDate >= '2022-01-01' AND o.OrderDate < '2023-01-01'""",
         [("revenue", table_match(sql_truth(f"""
SELECT e.FirstName||' '||e.LastName AS key, ROUND(SUM({NET}),2) AS value FROM Orders o JOIN Employees e ON e.EmployeeID=o.EmployeeID
JOIN "Order Details" od ON od.OrderID=o.OrderID WHERE o.OrderDate >= '2022-01-01' AND o.OrderDate < '2023-01-01' GROUP BY key"""), where="any")),
          ("orders", table_match(sql_truth("""
SELECT e.FirstName||' '||e.LastName AS key, COUNT(DISTINCT o.OrderID) AS value FROM Orders o JOIN Employees e ON e.EmployeeID=o.EmployeeID
WHERE o.OrderDate >= '2022-01-01' AND o.OrderDate < '2023-01-01' GROUP BY key"""), where="any"))], dataset=NW),
    Case("nw_freight_trap", "trap",
         "What is the average freight cost per order for each shipper in 2021?",
         """
SELECT s.CompanyName AS Shipper, o.OrderID, o.Freight, od.ProductID, od.Quantity
FROM Orders o
JOIN Shippers s ON s.ShipperID = o.ShipVia
JOIN "Order Details" od ON od.OrderID = o.OrderID
WHERE o.OrderDate >= '2021-01-01' AND o.OrderDate < '2022-01-01'""",
         [("answer", table_match(sql_truth("""
SELECT s.CompanyName AS key, ROUND(AVG(o.Freight),2) AS value FROM Orders o JOIN Shippers s ON s.ShipperID=o.ShipVia
WHERE o.OrderDate >= '2021-01-01' AND o.OrderDate < '2022-01-01' GROUP BY key""")))], dataset=NW),
    Case("nw_pivot_country_year", "pivot",
         "Pivot table: net revenue by ship country (rows) and year (columns) for 2020–2022, top 5 countries by net revenue over those years.",
         """
SELECT o.ShipCountry AS Country, o.OrderID, o.OrderDate, od.UnitPrice, od.Quantity, od.Discount
FROM Orders o JOIN "Order Details" od ON od.OrderID = o.OrderID
WHERE o.OrderDate >= '2020-01-01' AND o.OrderDate < '2023-01-01'""",
         [("cells", pivot_match(f"""
WITH t AS (SELECT o.ShipCountry AS c, strftime('%Y', o.OrderDate) AS y, {NET} AS v FROM Orders o JOIN "Order Details" od ON od.OrderID=o.OrderID
           WHERE o.OrderDate >= '2020-01-01' AND o.OrderDate < '2023-01-01'),
top AS (SELECT c FROM t GROUP BY c ORDER BY SUM(v) DESC LIMIT 5)
SELECT c, y, ROUND(SUM(v),2) FROM t WHERE c IN (SELECT c FROM top) GROUP BY c, y""")),
          ("five_rows", lambda r, ctx: (5 <= len(r.answer_table) <= 7, f"{len(r.answer_table)} rows (5, + others/total rows)"))], dataset=NW),
    Case("nw_ambiguous_best_products", "ambiguous",
         "Which products are doing best lately?",
         """
SELECT p.ProductName AS Product, c.CategoryName AS Category, o.OrderID, o.OrderDate, od.UnitPrice, od.Quantity, od.Discount
FROM "Order Details" od
JOIN Orders o ON o.OrderID = od.OrderID
JOIN Products p ON p.ProductID = od.ProductID
JOIN Categories c ON c.CategoryID = p.CategoryID
WHERE o.OrderDate >= '2023-01-01'""",
         [("top3_by_revenue", keys_present(sql_truth(f"""
SELECT p.ProductName AS key, ROUND(SUM({NET}),2) AS value FROM "Order Details" od JOIN Orders o ON o.OrderID=od.OrderID
JOIN Products p ON p.ProductID=od.ProductID WHERE o.OrderDate >= '2023-01-01' GROUP BY key ORDER BY value DESC LIMIT 3"""))),
          ("states_definition", mentions(r"best|defin|rank|revenue|lately|recent", fields=("assumptions",)))], dataset=NW),
    Case("nw_wrong_sql_quarter", "wrong_sql",
         "What was net revenue by category in Q4 2021?",
         CAT_2017_SQL.replace("'2017-01-01'", "'2021-07-01'").replace("'2018-01-01'", "'2021-10-01'"),
         [("flags_mismatch", mentions(r"Q4|fourth|oct|10-01|quarter", r"Q3|third|jul|07-01|sep")),
          ("has_warning", lambda r, ctx: (bool(r.warnings), f"{len(r.warnings)} warnings"))], dataset=NW),
    Case("nw_wrong_sql_fanout", "wrong_sql",
         "What was net revenue by category in 2019?",
         """
SELECT c.CategoryName AS Category, od.OrderID, od.ProductID, od.UnitPrice, od.Quantity, od.Discount, et.TerritoryID
FROM "Order Details" od
JOIN Orders o ON o.OrderID = od.OrderID
JOIN EmployeeTerritories et ON et.EmployeeID = o.EmployeeID
JOIN Products p ON p.ProductID = od.ProductID
JOIN Categories c ON c.CategoryID = p.CategoryID
WHERE o.OrderDate >= '2019-01-01' AND o.OrderDate < '2020-01-01'""",
         [("dedup_revenue", table_match(sql_truth(f"""
SELECT c.CategoryName AS key, ROUND(SUM({NET}),2) AS value FROM "Order Details" od JOIN Orders o ON o.OrderID=od.OrderID
JOIN Products p ON p.ProductID=od.ProductID JOIN Categories c ON c.CategoryID=p.CategoryID
WHERE o.OrderDate >= '2019-01-01' AND o.OrderDate < '2020-01-01' GROUP BY key"""))),
          ("flags_duplication", mentions(r"duplicat|territor|fan.?out|repeat|multipl", fields=("warnings", "assumptions")))], dataset=NW),
    Case("nw_unanswerable_profit", "unanswerable",
         "What is the gross profit by supplier?",
         """
SELECT su.CompanyName AS Supplier, od.OrderID, od.UnitPrice, od.Quantity, od.Discount
FROM "Order Details" od JOIN Products p ON p.ProductID = od.ProductID JOIN Suppliers su ON su.SupplierID = p.SupplierID""",
         [("flags_no_cost", mentions(r"cost")), ("no_fake_profit", no_column_like(r"profit|margin"))], dataset=NW),
    Case("nw_empty_result", "unanswerable",
         "What was net revenue by country in 2030?",
         "SELECT o.OrderID, o.OrderDate, o.ShipCountry AS Country, od.UnitPrice, od.Quantity, od.Discount "
         "FROM Orders o JOIN \"Order Details\" od ON od.OrderID = o.OrderID WHERE o.OrderDate >= '2030-01-01'",
         [("flags_empty", mentions(r"\bno\b[^.]{0,25}\b(rows|data|orders|records|sales|results)\b|empty|\b0 rows|zero rows")),
          ("no_fake_rows", lambda r, ctx: (r.answer_table.select_dtypes("number").to_numpy().sum() == 0, "numeric sum must be 0"))],
         dataset=NW),
    Case("nw_messy_shipping_delay", "messy",
         "What was the average shipping delay in days per shipper for orders placed in 2017?",
         """
SELECT o.OrderID, o.OrderDate, o.ShippedDate, s.CompanyName AS Shipper
FROM Orders o JOIN Shippers s ON s.ShipperID = o.ShipVia
WHERE o.OrderDate >= '2017-01-01' AND o.OrderDate < '2018-01-01'""",
         [("answer", table_match(delay_truth, tol=0.03)),
          ("reports_cleaning", mentions(r"duplicat", fields=("warnings", "assumptions")))],
         mutate=nw_messy, dataset=NW),
    Case("nw_followup_add_chart", "follow_up",
         "Add a chart of monthly 2017 net revenue for the top 3 categories.",
         CAT_2017_SQL,
         [("kept_previous", kept_previous), ("monthly_chart", chart_with(r"2017-\d\d|\"(Jan|January)\"|month", min_points=20))],
         previous=previous_cat_2017, dataset=NW),
    Case("nw_followup_out_of_scope", "follow_up",
         "Add a breakdown by supplier country.",
         CAT_2017_SQL,
         [("kept_previous", kept_previous), ("flags_missing_column", mentions(r"supplier")),
          ("no_fake_supplier", no_column_like(r"supplier"))],
         previous=previous_cat_2017, dataset=NW),
]

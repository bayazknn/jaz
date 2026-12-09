"""Analyze-phase eval cases.

Each case simulates phase 1's output: the user's question plus a *raw* SQL query (joins, select,
where only, no aggregation). `truth_sql` is a hand-written aggregate query giving the correct
answer, used only for scoring; the agent never sees it. `key` / `value` name the truth columns
the score compares.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    sql: str
    truth_sql: str
    key: str
    value: str


CASES = [
    Case(
        id="genre_revenue_2012",
        question="What were the top 10 genres by revenue in 2012? Also show their share of total revenue.",
        sql="""
SELECT g.Name AS Genre, il.UnitPrice, il.Quantity, i.InvoiceDate, i.InvoiceId
FROM InvoiceLine il
JOIN Invoice i ON i.InvoiceId = il.InvoiceId
JOIN Track t   ON t.TrackId = il.TrackId
JOIN Genre g   ON g.GenreId = t.GenreId
WHERE i.InvoiceDate >= '2012-01-01' AND i.InvoiceDate < '2013-01-01'""",
        truth_sql="""
SELECT g.Name AS key, ROUND(SUM(il.UnitPrice*il.Quantity),2) AS value
FROM InvoiceLine il JOIN Invoice i ON i.InvoiceId=il.InvoiceId
JOIN Track t ON t.TrackId=il.TrackId JOIN Genre g ON g.GenreId=t.GenreId
WHERE i.InvoiceDate >= '2012-01-01' AND i.InvoiceDate < '2013-01-01'
GROUP BY g.Name ORDER BY value DESC, key LIMIT 10""",
        key="Genre",
        value="revenue",
    ),
    Case(
        id="support_agent_performance",
        question="How does each sales support agent perform? Show revenue, number of customers they manage, "
        "and revenue per customer.",
        sql="""
SELECT e.FirstName || ' ' || e.LastName AS Agent, c.CustomerId, i.InvoiceId, i.InvoiceDate, i.Total
FROM Employee e
JOIN Customer c ON c.SupportRepId = e.EmployeeId
JOIN Invoice i  ON i.CustomerId = c.CustomerId""",
        truth_sql="""
SELECT e.FirstName||' '||e.LastName AS key, ROUND(SUM(i.Total),2) AS value
FROM Employee e JOIN Customer c ON c.SupportRepId=e.EmployeeId JOIN Invoice i ON i.CustomerId=c.CustomerId
GROUP BY key ORDER BY value DESC""",
        key="Agent",
        value="revenue",
    ),
    Case(
        id="aov_by_country",
        question="Which countries have an average order value above the overall average? "
        "Only consider countries with at least 10 orders.",
        sql="""
SELECT i.InvoiceId, i.BillingCountry AS Country, i.InvoiceDate, i.Total
FROM Invoice i""",
        truth_sql="""
SELECT BillingCountry AS key, ROUND(AVG(Total),2) AS value FROM Invoice
GROUP BY BillingCountry HAVING COUNT(*) >= 10 AND AVG(Total) > (SELECT AVG(Total) FROM Invoice)
ORDER BY value DESC""",
        key="Country",
        value="aov",
    ),
    Case(
        # Trap: the raw rows repeat Invoice.Total once per line. Summing it overstates revenue.
        id="artist_revenue_trap",
        question="Who are the top 5 artists by revenue, and how many orders included each of them?",
        sql="""
SELECT ar.Name AS Artist, il.InvoiceLineId, il.UnitPrice, il.Quantity, i.InvoiceId, i.Total AS InvoiceTotal
FROM InvoiceLine il
JOIN Invoice i ON i.InvoiceId = il.InvoiceId
JOIN Track t   ON t.TrackId = il.TrackId
JOIN Album al  ON al.AlbumId = t.AlbumId
JOIN Artist ar ON ar.ArtistId = al.ArtistId""",
        truth_sql="""
SELECT ar.Name AS key, ROUND(SUM(il.UnitPrice*il.Quantity),2) AS value
FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN Album al ON al.AlbumId=t.AlbumId
JOIN Artist ar ON ar.ArtistId=al.ArtistId GROUP BY key ORDER BY value DESC, key LIMIT 5""",
        key="Artist",
        value="revenue",
    ),
    Case(
        id="monthly_trend_top_countries",
        question="Show the yearly revenue trend for the top 5 countries by total revenue. "
        "Which of them grew from 2009 to 2013?",
        sql="""
SELECT i.InvoiceId, i.InvoiceDate, i.BillingCountry AS Country, i.Total
FROM Invoice i""",
        truth_sql="""
SELECT BillingCountry AS key, ROUND(SUM(Total),2) AS value FROM Invoice
GROUP BY key ORDER BY value DESC LIMIT 5""",
        key="Country",
        value="revenue",
    ),
]

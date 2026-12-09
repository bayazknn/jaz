# Chinook music store — semantic context

A digital music store. Customers buy tracks; each purchase is an Invoice with one or more
InvoiceLines (one per track). Sales period: 2009-01-01 to 2013-12-22. Currency: USD.

## Tables
- **Invoice** (one row per order): InvoiceId, CustomerId, InvoiceDate, BillingCity, BillingCountry,
  Total. `Total` is the order total and already equals SUM(UnitPrice * Quantity) of its lines.
- **InvoiceLine** (one row per track sold): InvoiceLineId, InvoiceId, TrackId, UnitPrice, Quantity.
- **Track**: TrackId, Name, AlbumId, MediaTypeId, GenreId, Composer, Milliseconds, Bytes, UnitPrice (list price).
- **Album**: AlbumId, Title, ArtistId. **Artist**: ArtistId, Name.
- **Genre**: GenreId, Name. **MediaType**: MediaTypeId, Name.
- **Customer**: CustomerId, FirstName, LastName, Company, City, Country, SupportRepId → Employee.EmployeeId.
- **Employee**: EmployeeId, FirstName, LastName, Title, ReportsTo, HireDate. Sales Support Agents
  are the employees customers are assigned to.

## Business metrics (canonical definitions)
- **Revenue**: SUM(InvoiceLine.UnitPrice * InvoiceLine.Quantity). At order level, SUM(Invoice.Total) is
  the same number. NEVER sum Invoice.Total over rows that were joined to InvoiceLine: each order's
  Total then repeats once per line and revenue is overstated.
- **Orders**: COUNT(DISTINCT InvoiceId).
- **Units sold**: SUM(InvoiceLine.Quantity).
- **AOV (average order value)**: Revenue / Orders.
- **Active customers**: COUNT(DISTINCT CustomerId) with at least one invoice in the period.
- **Revenue per customer**: Revenue / Active customers.
- Time grain: months are calendar months of InvoiceDate; years are calendar years.

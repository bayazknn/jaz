# Northwind Traders — semantic context

A food and beverage wholesaler. Customers place Orders; each order has one or more Order Details
lines (one per product). Orders span 2012-07-10 to 2023-10-28. Currency: USD.

## Tables
- **Orders** (one row per order): OrderID, CustomerID, EmployeeID, OrderDate, RequiredDate,
  ShippedDate (NULL when not shipped yet), ShipVia → Shippers.ShipperID, Freight, ShipCity, ShipCountry.
  `Freight` is the shipping cost of the whole order.
- **"Order Details"** (one row per order line): OrderID, ProductID, UnitPrice, Quantity, Discount
  (a fraction, 0.15 = 15% off).
- **Products**: ProductID, ProductName, SupplierID → Suppliers, CategoryID → Categories,
  UnitPrice (current list price), UnitsInStock, Discontinued.
- **Categories**: CategoryID, CategoryName. **Suppliers**: SupplierID, CompanyName, Country.
- **Customers**: CustomerID, CompanyName, City, Country. **Shippers**: ShipperID, CompanyName.
- **Employees**: EmployeeID, FirstName, LastName, Title, ReportsTo.
  **EmployeeTerritories**: EmployeeID, TerritoryID. An employee covers several territories.
- Date columns are text. Some values are dates only (`2016-07-04`), others include a time
  (`2019-03-02 14:21:07`).

## Business metrics (canonical definitions)
- **Net revenue**: SUM(UnitPrice * Quantity * (1 - Discount)) over order lines. Use the line's
  UnitPrice (the price charged), not Products.UnitPrice (today's list price).
- **Orders**: COUNT(DISTINCT OrderID).
- **Units sold**: SUM(Quantity).
- **Average order value**: Net revenue / Orders.
- **Freight per order**: average of Orders.Freight over distinct orders. Freight is order-level:
  never sum or average it over order-line rows.
- **Shipping delay**: days from OrderDate to ShippedDate, for shipped orders only.
- Time grain: calendar months and years of OrderDate.
- No product cost or supplier price is stored, so profit and margin cannot be computed.

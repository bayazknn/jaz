---
when: the data may contain duplicate rows, or you are about to drop duplicates
---
Only de-duplicate on a unique row key (a line id, or a combination such as order id + product id). If the extract has no unique key, identical rows can be distinct real records (two lines with the same order, price and quantity): keep them, and say in warnings that the fetch step should select the row key. Never sum or average an order-level column over line-level rows: take one value per order first.

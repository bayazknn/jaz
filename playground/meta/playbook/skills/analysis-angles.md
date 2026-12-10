---
when: planning extra analytics and charts for any question (read this first)
---
Depth = angles that EXPLAIN the answer, not re-cuts of it. Names: G = answer group column, M = metric on line rows, ORDER = order id, SEG = a place/customer/category column not in the answer, yr/mon = int columns from the main date.
Pick 3 angles by what the profile shows:
1 Drivers (always): metric = orders x value per order (or units x avg price) per group; say which factor separates #1 from #2. A factor equal for all groups (one price) explains nothing: use customers x value per customer.
2 Change: date spans 2+ years -> per group first vs last year and share of the total change; one year -> by month for the top 3.
3 Contrast: M of the top 3 groups split by SEG, % within each group (groups as columns). A SEG table of the overall total explains nothing about G: never.
4 Concentration: top-N share; top items or customers inside the leading group.
5 Distribution (average or duration metric): read average-metric-drivers (outliers, size, mix vs rate).
6 Drill-down: take the biggest move you found (group with the largest change, peak vs low month, an outlier) and split it by SEG or by orders x value per order: say what caused it.
Code (adapt names, same cell):
drv = df.groupby(G).agg(m=(M,'sum'), orders=(ORDER,'nunique')).sort_values('m', ascending=False)
drv['per_order'] = drv['m'] / drv['orders']
a, b = drv.iloc[0], drv.iloc[1]
why = 'more orders' if abs(np.log(a['orders']/b['orders'])) >= abs(np.log(a['per_order']/b['per_order'])) else 'higher value per order'
top = drv.index[:3].tolist()
x = df[df[G].isin(top)]
ct = x.pivot_table(index=SEG, columns=G, values=M, aggfunc='sum', fill_value=0)
ct = (ct / ct.sum() * 100).round(1)
ct = ct.loc[x.groupby(SEG)[M].sum().nlargest(8).index]
p = df.groupby([G, 'yr'])[M].sum().unstack(fill_value=0)
y0, y1 = p.columns.min(), p.columns.max()
chg = (p[y1] - p[y0]).sort_values()
mover = chg.abs().idxmax()
mv = df[df[G] == mover].groupby([SEG, 'yr'])[M].sum().unstack(fill_value=0).reindex(columns=[y0, y1], fill_value=0)
mv['change'] = mv[y1] - mv[y0]
One year instead: mo = df.groupby('mon').agg(m=(M,'sum'), orders=(ORDER,'nunique')); mo['per_order'] = mo['m']/mo['orders']; compare mo['m'].idxmax() with mo['m'].idxmin() on orders vs per_order.
Summary: one finding per angle, each with a number AND a comparison or cause ("A leads on 2.1x the orders at the same price per unit"; "B fell 26%, 70% of it from fewer orders in region R"). Never "the chart shows". Extra tables <= 15 rows; chart the 2 angles that explain most.

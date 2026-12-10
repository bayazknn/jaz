---
when: every question: the driver, change and contrast tables that explain the answer (read this first)
---
Placeholders: G group, M metric built on line rows, ORDER order id, QTY quantity, SEG second dimension; yr/mon int columns from the date. Exact profile names.
A) Drivers (count x average):
drv = df.groupby(G).agg(metric=(M,'sum'), orders=(ORDER,'nunique'), units=(QTY,'sum'))
drv = drv.sort_values('metric', ascending=False)
drv['per_order'] = drv['metric'] / drv['orders']
drv['avg_price'] = drv['metric'] / drv['units'].replace(0, np.nan)
a, b = drv.iloc[0], drv.iloc[1]
r_cnt, r_val = a['orders']/b['orders'], a['per_order']/b['per_order']
why = 'more orders' if abs(np.log(r_cnt)) >= abs(np.log(r_val)) else 'higher value per order'
Say: f"{drv.index[0]} leads on {why}: {r_cnt:.1f}x the orders, {r_val:.1f}x the value per order of {drv.index[1]}"
If QTY is always 1 or absent, drop units/avg_price. No ORDER id: use rows=(M,'size').
B) Change. Several years:
p = df.groupby([G, 'yr'])[M].sum().unstack(fill_value=0)
y0, y1 = p.columns.min(), p.columns.max()
chg = pd.DataFrame({'first': p[y0], 'last': p[y1]})
chg['change'] = chg['last'] - chg['first']
chg['change_pct'] = chg['change'] / chg['first'].replace(0, np.nan) * 100
tot = chg['change'].sum()
chg['share_of_change_pct'] = chg['change'] / tot * 100 if tot != 0 else np.nan
o = df.groupby([G,'yr'])[ORDER].nunique().unstack(fill_value=0)
chg['orders_chg_pct'] = (o[y1] / o[y0].replace(0, np.nan) - 1) * 100
chg['per_order_chg_pct'] = ((p[y1]/o[y1].replace(0,np.nan)) / (p[y0]/o[y0].replace(0,np.nan)) - 1) * 100
Say which group moved the total most, and if orders or per order did it. One year: by month
mo = df.groupby('mon').agg(metric=(M,'sum'), orders=(ORDER,'nunique'))
mo['per_order'] = mo['metric'] / mo['orders']
hi, lo = mo['metric'].idxmax(), mo['metric'].idxmin()
Sentence: peak month hi vs low month lo: orders ratio and value-per-order ratio, which one explains the swing.
C) Contrast by SEG for the top 3 groups:
top = drv.index[:3]
x = df[df[G].isin(top)]
s = x.groupby(SEG)[M].sum().sort_values(ascending=False)
keep = s.index[:5]
x = x.assign(seg=x[SEG].where(x[SEG].isin(keep), 'Other'))
ct = x.pivot_table(index='seg', columns=G, values=M, aggfunc='sum', fill_value=0)
ct = (ct / ct.sum() * 100).round(1)
Sentence: where a group differs most from the others (e.g. "62% of Y comes from segment S vs 12% for the other groups").
Charts: line of the change (<=5 lines); bar/heatmap of C or scatter orders vs per_order. Every table and column you add gets interpreted in one summary sentence with a number and a comparison.

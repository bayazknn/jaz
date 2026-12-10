---
when: planning extra analytics and charts for any question (read this first)
---
Depth = angles that EXPLAIN the answer. G = answer group, M = metric on line rows, ORDER = order id, SEG = place/customer/item column not in the answer, yr/mon = int date parts.
Pick 3 angles the profile supports:
1 Drivers (always): metric = orders x value per order (or units x avg price) per group; say which factor separates #1 from #2. A factor equal for all groups (one price) explains nothing: use customers x value per customer.
2 Change: 2+ years -> per group first vs last year and change; one year -> by month for the top 3.
3 Contrast: M of the top 3 groups split by SEG, % within each group (groups as columns). Never a SEG table of the overall total.
4 Concentration: top-N share; top items/customers in the leading group.
5 Distribution (average metric): count, mean, median, max per group; ranking on the median?
6 Who caused the gap: for the biggest gap you found (#1 vs #2, the group with the largest change, peak vs low month) which SEG values make it up: contrib() (sum metrics only; averages: group means per SEG).
Code (adapt names):
drv = df.groupby(G).agg(m=(M,'sum'), orders=(ORDER,'nunique')).sort_values('m', ascending=False)
drv['per_order'] = drv['m'] / drv['orders']
a, b = drv.iloc[0], drv.iloc[1]
why = 'more orders' if abs(np.log(a['orders']/b['orders'])) >= abs(np.log(a['per_order']/b['per_order'])) else 'higher value per order'
top = drv.index[:3].tolist()
x = df[df[G].isin(top)]
ct = x.pivot_table(index=SEG, columns=G, values=M, aggfunc='sum', fill_value=0)
ct = (ct / ct.sum() * 100).round(1)
ct = ct.loc[x.groupby(SEG)[M].sum().nlargest(8).index]
def contrib(ma, mb, by):
    d = df[ma].groupby(by)[M].sum().sub(df[mb].groupby(by)[M].sum(), fill_value=0)
    t = d.reindex(d.abs().sort_values(ascending=False).index[:8]).to_frame('gap')
    t['share_of_gap_pct'] = (t['gap'] / d.sum() * 100).round(1) if d.sum() != 0 else np.nan
    return t.round(2).reset_index()
Gap #1 vs #2: contrib(df[G] == drv.index[0], df[G] == drv.index[1], SEG)
Change of a group: contrib((df[G] == g) & (df['yr'] == y1), (df[G] == g) & (df['yr'] == y0), SEG)
Peak vs low month: contrib(df['mon'] == hi, df['mon'] == lo, SEG)
(y0, y1 = df['yr'].min(), df['yr'].max(); mo = df.groupby('mon')[M].sum(); hi, lo = mo.idxmax(), mo.idxmin())
Summary: every number from computed variables in f-strings, never typed. One finding per angle: number + comparison + cause ("B fell 26%, 70% of it in S1 and S2"). Each sentence concludes. Tables <= 15 rows; chart the 2 angles that explain most.

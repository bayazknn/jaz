---
retired: v2 eval2 - read 9x, no depth gain on its target cases (freight 3,4->4,4; delay 4,4->4,4), and on aov_by_country it led to an improvised top-customer exclusion that hit 20 iterations (fail) and a 1-step depth-3 run; outlier/median test folded back into analysis-angles angle 5
when: the asked metric is an average or rate per order, per customer, per item or per day (average order value, cost per order, days of delay): how to explain why groups differ
---
An average differs between groups for 3 reasons: a few large values (outliers), bigger orders (size), or a different mix of segments (mix vs rate). Test all 3 in the build cell, one table each (<= 15 rows). Names: G group, V the per-row value (one row per order or per event: dedupe to that grain first), SIZE an order-size measure (order value, units, lines), SEG a place/customer/category column.
1 Outliers: per group count, mean, median, max, mean without the largest value.
d = o.groupby(G)[V].agg(n='count', mean='mean', median='median', max='max')
d['mean_wo_max'] = (o.groupby(G)[V].sum() - d['max']) / (d['n'] - 1)
Say if the ranking changes on median or mean_wo_max.
2 Size: per group mean V, mean SIZE and V / SIZE (rate per unit of size).
r = o.groupby(G).agg(v=(V,'mean'), size=(SIZE,'mean'))
r['v_per_size'] = r['v'] / r['size']
If v_per_size is nearly equal across groups (within 5%), the gap comes from order size, not from the group: say so with both numbers.
3 Mix vs rate (like-for-like): mean V by G within the top 5 SEG values.
top_seg = o[SEG].value_counts().index[:5]
lf = o[o[SEG].isin(top_seg)].pivot_table(index=SEG, columns=G, values=V, aggfunc='mean').round(2)
wins = (lf.idxmax(axis=1) == d['mean'].idxmax()).sum()
If the #1 group leads in most SEG rows (wins >= 3 of 5), its lead is its own rate; otherwise it comes from where it operates (mix). State which.
Robustness: compare the #1 vs #2 gap with the month-to-month or within-group spread (median absolute swing); if the gap is smaller, say the ranking is fragile.
Summary: 'A is highest at X, Y% above B; not outlier-driven (median also leads) / driven by larger orders (same Z per unit) / holds in 4 of 5 regions, so it is the rate, not the mix.'

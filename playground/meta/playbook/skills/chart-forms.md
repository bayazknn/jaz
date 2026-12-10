---
when: choosing what each chart should be (read before building any chart)
---
You choose the FORM; the system applies colors, fonts, sizes and tooltips (never set color values, schemes, config, width or height).
Pick by the reader's job:
- Compare magnitudes or rank: horizontal bar (y = category sorted by "-x", x = measure). Many categories: top 10-15 plus 'Other'.
- Trend over time: line (x = temporal or ordered period, y = measure); 2-5 series via color; more series: top 5 + 'Other', or one line per small multiple.
- One series matters, others are context: emphasis, color = condition (the focus value in color, the rest gray via a 'Focus' yes/no field).
- Part-to-whole: ranked bars of share (not a pie). Share over time or across several wholes: stacked bar with color = part (max 6 parts + 'Other').
- Two dimensions x one measure (pivot): heatmap, mark rect with color = measure (quantitative).
- Relationship between two measures per entity: point (scatter), x and y quantitative, tooltip carries the name.
- Distribution: boxplot, or bar of binned counts.
- Before vs after per item: two points per item joined by a rule (dumbbell), or grouped bar of 2.
Never: two y-axes (make two charts, or index both to 100), a pie, a one-bar chart (put the number in the summary), more than 8 colors, the same data twice in another mark.
Every encoding needs field + type (nominal, ordinal, quantitative, temporal); each field must exist in data.values. Title = the takeaway ("North region leads with 41% of sales"), not the variable names.
Build every chart with this helper (define it once at the top of the build cell; it keeps brackets balanced):
def chart(title, mark, d, x, y, xt='nominal', yt='quantitative', color=None):
    enc = {'x': {'field': x, 'type': xt}, 'y': {'field': y, 'type': yt}}
    if yt == 'nominal': enc['y']['sort'] = '-x'
    if color: enc['color'] = {'field': color, 'type': 'nominal'}
    return Chart(title=title, vega_lite={'mark': mark, 'encoding': enc, 'data': {'values': d.round(2).to_dict('records')}})
Ranking: chart(t, 'bar', d, 'Revenue', 'Group', 'quantitative', 'nominal'). Trend: chart(t, 'line', d, 'Month', 'Revenue', 'ordinal', color='Group'). d holds only those columns, ints not datetimes.

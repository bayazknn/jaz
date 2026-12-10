---
when: building the final report once the numbers are known
---
agg = df.groupby(key).agg(Revenue=(...), Orders=(order_col, 'nunique')).sort_values(..., ascending=False).reset_index(); answer = agg.head(N), renamed once; build charts from that same final table with a small helper (df.round(2).to_dict('records'), plain Python numbers); then return AnalysisReport(answer_table=..., summary=..., extra_tables={...}, charts=[...], assumptions=[...], warnings=[...]) in the same cell.

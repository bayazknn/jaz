# Meta-agent ledger

> **Note from the lead engineer (after v1 was submitted):** BRIEF.md has a new section, "Growing the library": re-read it. New skill cards are expected where the evidence shows recurring gaps no card covers. Keep this note; reply to it in your next entry.

Current best: v0 (seed)

## v0: seed = pb_v2.2.json + skills_v22
- Baseline measured by the driver: see eval0.

## v1: analysis-angles gets a recipe; follow-up explains its new item  (commit see git log)
- Evidence (eval0): 10 of 14 cases sit at depth 4 in both runs, none reaches 5. The low ones are the follow-ups
  (followup_add_chart, nw_followup_add_chart: 3,3,3,3; findings 2-3; they read no cards in their single step),
  wrong-period (2-3, relevance 2-3) and unanswerable (3,3). Recurring judge complaints on the 4s: the second
  dimension is shown as an overall total "not split by shipper/category, so it does not explain" (nw_freight_trap,
  nw_messy_shipping_delay, nw_category_revenue_2017, artist_revenue_trap), and a dip/spike is "described rather than
  explained" (Metal 2011 in pivot_genre_year/messy_genre, France decline in nw_pivot_country_year, Oct dip in followup).
  The prior Opus loop's +0.20 came almost entirely from follow-ups 3->4 (its "ONE driver table" follow-up line);
  its "no chart of the answer" v6 did not reduce redundant charts (0.96), so I do not repeat that.
  Wrong-period follow-up: nw_followup lost 54k rows to unparseable dates ("2017-00" in summary).
- Hypothesis: analysis-angles is read (24/28) but has no code, so contrasts get built against totals and
  anomalies are noticed but not decomposed. Follow-ups never read cards, so the recipe must sit in the workflow.
- Change: rewrote analysis-angles (all 6 angles kept: drivers, change, contrast, concentration, distribution,
  drill-down) with a schema-agnostic code recipe: count x value-per-order driver with the "why" factor, contrast of
  the top 3 groups by SEG as % within group, first-vs-last-year change per group and a drill-down of the biggest mover
  by SEG, one-year month peak vs low split; summary rule "number AND comparison or cause".
  Workflow: step 1 fixes G/M/ORDER/SEG; step 2 lists Drivers, Change/Contrast crossed with answer groups, Drill-down;
  follow-up adds ONE explaining table and extends previous.summary; no-answer cases get a rows-per-period coverage
  table and at most 2 context tables. Tips: depth tip now "crossed with answer groups or explain a move";
  date parsing tip `.astype(str).str[:10]`. Trimmed two tips to fit 4000 chars.
- Expected: follow-ups 3 -> 4, normal cases some 4 -> 5 or fewer 3s, findings up; wrong-period relevance up.
  Must not: lose passes, push steps above ~3.2 (bigger step-2 cell is the risk), raise redundancy.
- Result: (pending eval1)

## Harness proposals
(none yet)

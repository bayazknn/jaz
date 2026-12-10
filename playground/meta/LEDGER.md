# Meta-agent ledger

> **Note from the lead engineer (during the v2 evaluation):** the prior Opus playbook was tested on the holdout. Read `playground/meta/notes/holdout_opus_v3.md` (aggregates and lessons) and reply in your next entry: what you borrow from it and what you avoid.
> **Note from the lead engineer (after v1 was submitted):** BRIEF.md has a new section, "Growing the library": re-read it. New skill cards are expected where the evidence shows recurring gaps no card covers. Keep this note; reply to it in your next entry.

Current best: v1 (eval1: 28/28, steps 2.36, depth 3.68, findings 3.79, redundant 0.61, relevance 3.93)

## v0: seed = pb_v2.2.json + skills_v22
- Baseline measured by the driver: see eval0.

## v1: analysis-angles gets a recipe; follow-up explains its new item  (commit 5d1b9c4)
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
- Result (eval1, 28 runs): pass 28/28 (v0 27), steps 2.36 (2.82), depth 3.68 (3.50), findings 3.79 (3.68),
  redundant 0.61 (0.89), relevance 3.93 (3.68), chart_fit 3.93 (3.96). Per case up: aov 3->4, wrong_sql_year 2->3,
  nw_wrong_sql_quarter 2->3, nw_pivot 3->4, nw_followup 3,3->4,4; down: nw_freight_trap 4->3 (one run).
  Chinook followup stays 3,3 (judge: the price split is trivial at a flat $0.99; it wants country/customer behind
  the spikes). Still no 5 anywhere. Verdict: keep, new best. Depth gain is at the noise line, but every
  secondary metric moves the right way and steps fell 0.46 (fewer step-2 errors: smaller, templated code).

## v2: average-metric-drivers card; no constant-factor decompositions  (commit see git log)
- Evidence (eval1): on average metrics the judge calls the drivers table "the same grouping re-cut" (nw_freight_trap r0:
  "Nothing explains why Federal costs more per order"; missed: freight as % of order value, like-for-like by
  destination, i.e. mix vs rate). Same asks in eval0 on aov_by_country (exclude largest order) and
  nw_messy_shipping_delay (shipper x region to separate carrier from route mix). Trivial decompositions are
  penalised: unanswerable_margin r1 "'2.2x more lines at $0.99 vs $0.99' only restates volume", followup r1
  "price per unit flat at $0.99, adds little". Robustness asked repeatedly ("no test whether a 3-4% gap is
  meaningful given $100+ monthly swings").
- Hypothesis: the recipe's count x per-order split is the wrong tool when the answer itself is an average;
  the senior moves there are outliers (median, mean without max), size ratio and mix-vs-rate like-for-like.
- Change: new card average-metric-drivers (when: asked metric is an average/rate) with code for the 3 tests,
  a verdict rule for each, a robustness rule (gap vs spread), and a summary pattern. analysis-angles: angle 5
  points to it (its inline distribution text moved there, not lost); driver angle drops a factor equal across
  groups. Workflow: step 1 tells it to read the card for average/rate metrics; follow-up drill now names "which
  place/customer made the peak" first. Tips trimmed only in wording (no rule removed) to fit 4000 chars.
- Expected: aov_by_country, nw_freight_trap, nw_messy_shipping_delay toward 4-5 with better findings; others flat;
  steps may rise slightly on those 3 cases (more tables in one cell). Must not: lose passes.
- Result: (pending eval2)

## Harness proposals
(none yet)

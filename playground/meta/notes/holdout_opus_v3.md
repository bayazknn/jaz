# Holdout result of the prior Opus attempt (pb_v3_20261210_131816), shared by the lead engineer

Aggregates only: holdout cases stay unseen by you so the final holdout test of your version stays fair.
Setup: 14 holdout cases (both databases, wide extracts) x 2 runs, Qwen analyst, judge v2.

| config | pass | steps | prompt tokens | depth | findings | perspectives | redundant | relevance | chart fit |
|---|---|---|---|---|---|---|---|---|---|
| pb_v2.2 + variant v22 (old task) | 28/28 | 2.46 | 19.0k | 3.19 | 3.22 | 4.37 | 0.81 | 3.74 | 3.78 |
| pb_v2.2 + v23 (= your v0) | 28/28 | 2.29 | 16.7k | 3.22 | 3.63 | 4.00 | 0.81 | 3.78 | 3.59 |
| Opus pb_v3 + v23 | 28/28 | 2.86 | 26.1k | 3.43 | 3.71 | 3.96 | 0.89 | 3.89 | 3.75 |

Case-stratified bootstrap, 95% CI, vs pb_v2.2 + v22:
- task v3 alone: findings +0.39 [+0.07, +0.71], depth +0.04 [-0.39, +0.43]
- Opus pb_v3: depth +0.32 [+0.04, +0.61], findings +0.50 [+0.18, +0.82], steps +0.39 [-0.36, +1.11]

What this says, and what to take from it:
1. The fixed drivers/change/contrast recipe (`explain-drivers`, tables A/B/C forced in the workflow)
   DOES transfer to unseen questions: +0.21 depth over your v0 on holdout. Explaining the answer with
   a decomposition is the lever the judge rewards, and it generalizes. Worth borrowing.
2. Its costs are also real: prompt tokens +56% over v0 (a long card read on every question plus 3
   forced tables), steps +0.57 over v0, and fewer distinct perspectives (3.96 vs 4.37 for the old
   setup): a fixed trio crowds out the other angles (distribution/outliers, mix, drill-down).
3. Holdout depth is lower than train depth for every config (v0: 3.22 holdout vs 3.50 train):
   the holdout questions are harder to deepen, so judge improvements on train by how general they are.
The goal for your versions: Opus-level depth/findings gains with v0-level steps and tokens and
without losing breadth. Your v1 on train (2.36 steps, depth 3.68, redundant 0.61) points that way.
The Opus card text is at playground/analyze/playbooks/skills_v3_20261210_131816/explain-drivers.md;
borrow from it freely (as new cards or merged into existing ones, per the library rules).

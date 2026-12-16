# About this run

The check run that rejected dropping the assumptions penalty (candidate C in
[`../gate-tuning-plan.md`](../gate-tuning-plan.md)). The runner named it `new-gate`, as the report
header shows. The folder was renamed afterwards so the name says what it showed.

Claude Haiku 5.5, effort `medium`, every question asked twice, on uncommitted code where listed
assumptions carried no penalty. `meta.json` records commit `f4429f8`, which still had the old
penalty.

Result: 53/55 answerable questions correct. Two wrong questions:

- `running_total_2024`, the "through 2024" reading explained in the 2026-12-15 Haiku run's note.
  Both attempts asked first.
- `top3_products_units`, a new miss on one of two attempts. Asked which 3 products "sold the
  most units across all orders", it left out cancelled orders. That's a fair reading of "sold",
  but the gold counts all orders, as "across all orders" says, and the other attempt read it
  the same way. The gold was not changed. The model scored this answer exactly 0.70 and listed
  4 assumptions. With no penalty it sat right on the threshold and **ran without asking**. The
  old penalty would have brought it to 0.55, and the halved one to 0.625, so either would have
  stopped it.

That was the case the plan named in advance: a wrong answer the model scored 0.70 or more that
only the penalty stopped. So C was rejected and B (half the old penalty) was adopted.

# Executive Brief & Solution Recommendation

**Start in Shadow.** Give AP one queue for disputed invoices and measure repeat work before widening automation. Keep the existing payment process authoritative. All prototype transfers are simulated.

**Case Provided** figures of $2M annual losses, 30% errors and five days of delay need definitions. Ask Finance for the recoverable loss mix and period, the unit and denominator of an error, and the clock start, stop and planned waits. None is a verified baseline. See the [case context](Galatiq-HLD.md#1-business-case).

## Priorities and accountability

| Priority and workflow | Process owner | Budget owner | Approval authority | Evidence provider and missing inputs | Validate against a matched baseline |
|---|---|---|---|---|---|
| 1 · Reduce rework. AP opens the cited field, assigns one owner and logs follow-up. | AP manager | CFO | AP manager accepts procedure, separate AP approver decides invoices | AP staff supply volume by format, repeat touches and active minutes. Procurement confirms terms, warehouse confirms delivery, supplier corrects source. | Active minutes and repeat touches per unique invoice, including open exceptions |
| 2 · Protect funds. Compare repeats, revalidate edits and reconcile uncertain transfers by ID. | AP manager with IT incident lead | CFO | Authorized AP then distinct VP at L3. Auditor independently checks history. | Finance supplies delegation and loss records, IT supplies ledger evidence and payee controls | Unauthorized and duplicate debits per obligation, verified net loss after recoveries and false holds |
| 3 · Grow with cash visibility. CFO drills from weekly exposure to scheduled, blocked and settled items. | Finance lead | CFO | CFO approves forecast and business case. Payment authority stays separate. | AP supplies due and paid dates, Finance supplies calendar, growth and hiring plan. PE investors receive CFO aggregates only. | On-time share of due obligations, forecast variance and backlog age at comparable volume |

External parties have no login. IT cannot authorize an invoice. A stock count alone cannot establish delivery or price.

## Day-one acceptance

- [ ] AP reviewer opens the [gallery](gallery/index.md), explains 20 requested versus five available, identifies the AP owner and checks that a repeat links without a second obligation.
- [ ] AP reviewer traces the corrected $15,000 to separate AP and VP decisions and distinguishes scheduled from settled.
- [ ] CFO opens Monday Morning Brief, drills to a receipt, reconciles settled within weekly totals and avoids adding overlapping 7-day and 30-day windows.
- [ ] CFO signs off on definitions, spend limit, error tolerance, escalation deadline and minimum evidence by stratum before a pilot. Leave missing values unknown.

## Pilot gates

Critique runs on every invoice once a recommendation exists. Human sampling adds an AP check even when the invoice qualifies for automatic approval.

1. **Shadow** uses separate stores and blind submissions. Freeze inputs, policy and a comparable manual cohort. Independently adjudicate disagreements and probability-sample agreements by format. Report coverage, uncertainty and unresolved cases. Require a witnessed recovery drill, validated identities, privacy approval and agreed safety and cost thresholds before progressing.
2. **Assisted** keeps AP decision authority even at low value. Review erroneous holds and missed risks weekly. Require measured handling improvement within cost and quality limits and zero unauthorized or repeat debits before narrowing human review.
3. **Limited** admits only approved low-risk suppliers with sampling, complete evidence and independent critique. AP manager proposes, VP reviews. Compare sampled outcomes and workload against Assisted. Require renewed finance sign-off and held-out regression checks before expansion.
4. **Expanded** adds reviewed cohorts incrementally. Keep sampling, tier floors and monthly controls. Stop on a critical error, uncertain settlement or breached limit. IT pauses, AP reconciles with IT and records manual ownership. Restore stricter Assisted policy through a reviewed new version. Follow [independent resume](it-runbook.md#pause-and-resume). Rollback cannot undo an accepted transfer.

## Scope and economics

| Status | Capability or amount | Evidence, assumptions and prerequisites |
|---|---|---|
| Available now · Measured | Offline processing, 72 arm trials, zero provider calls and $0 provider spend. Full processing cost unknown. | [Evaluation](evaluation.md). Missing infrastructure allocation and approved time. Local simulated bank. |
| Modeled · Estimated labor | Monthly hours × loaded rate | Assumption for planning only. Use verified active minutes / 60 and a dated client rate. Waiting time is separate. |
| Modeled · Estimated savings | Hypothetical 12-month net $20,000 | Assumption for the simulator. $200,000 duplicate loss × 40% avoided less $60,000 implementation, assuming no other costs. Validate incremental running costs and actual recoveries first. Capacity is separate from cash savings. |
| Future F48 | Bank release and reconciliation | Verified beneficiaries and changes, contracted idempotency and lookup retention, calendar, statements and adjustments. Separate currency and discount rules. |
| Future F79 | Mail, replies, drafts, splitting and supplier access | Consent, document rights, separation, verified identities and scoped access |
| Future F79 | ERP, supplier master and three-way match | Fresh approved masters, orders, receipts, prices and reconciliation rules |
| Future F79 | Adaptive sampling, budgets, critique, audit detection and learning | Verified labels, representative holdout, calibration, safety review, independent release, monitoring and rollback |
| Future F79 | Multi-company operations and disaster recovery | Tenant isolation, policy owners, protected retention and proven recovery |

## Future-only supplier status mockup

Synthetic illustration. No portal or messaging is enabled.

| Invoice | Amount | Received date | Payment status | Expected date | Next action | Last update |
|---|---|---|---|---|---|---|
| SAMPLE-42 | USD 500 | 2026-01-05 | Awaiting information | Unconfirmed | Please confirm the due date | 2026-01-06 |

For a decision walkthrough, compare [the scheduled and paid snapshots](gallery/index.md#extended). The [release review](final-review.md) explains how to verify the debit independently and which cases count toward the comparison.

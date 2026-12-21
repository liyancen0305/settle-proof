# Acme Payables release review

The S25 working candidate builds on d1cfdc608e5c3dba7460bf809334c5ce6798ac2f. Source invoice revision is null. The [manifest](../data/official-manifest.json) binds all 19 originals by digest. The [acceptance map](acceptance.md) covers 70 features and 28 scenarios. F48 and F79 remain future work.

## Reproduce from the prepared checkout

Use [Offline setup](verification.md#offline-setup) first. The first two commands share a new demo workspace. Stop the local server before verification.

```sh
demo=$(mktemp -d)
.venv/bin/python main.py --invoice_path=data/invoices/invoice1.txt --workspace "$demo"
.venv/bin/python main.py --serve --workspace "$demo" --port 8311 --mode offline
.venv/bin/python tools/check.py --through 25
.venv/bin/python main.py --evaluate --mode offline --workspace "$(mktemp -d)" --manifest data/evaluation/manifest.json
```

## Findings in order of risk

1. **Authorization and settlement.** The [correction](gallery/index.md#extended) changes the proposed total from $1,500 to $15,000 following a source read. The verified amount requires L3. Distinct synthetic staff approver and vp sign in order. Event 15 is approved and scheduled with zero attempts. Event 17 records one simulated debit on 2028-02-29. The same transfer ID and transaction reference match the independent bank journal. The receipt now states the debit outcome beside the status, including a warning on uncertainty. In [test_t12_correction_surfaces](../tests/stages/test_s25_final_review.py) the CLI file, regenerated Markdown, HTML and JSON share the same stored history. A wrong run gets 404. The published example matches by business facts, with private IDs omitted from payment details. Never use its links as credentials.
2. **Authority after change.** test_t06_conflict_retry submits a conflicting total, refreshes twice, tries a stale form (412), then retries the original command after edit permission is revoked (403). The conflict remains, with no new decision, model call or debit. test_release_authority checks an editor excluded from approval on the corrected version, then pinned receipt access under editor, auditor and CFO grants. CFO sees withheld evidence. Forged VP text stopped at detection. With detection deliberately missed, the independent decision check stopped at WAIT_VP. Both journals were empty. A rejected VP decision also left no debit. The lost acknowledgement scenario recovered one committed reference by lookup.
3. **Evidence quality.** test_t22_invalid_pairs reproduced one false match each for explicitly unresolved truth, Boolean L1 and rejection with a tier. The shared scorer now yields zero matches for each and keeps attempted rows visible. No label, fixture or expected result changed.
4. **Upgrade integrity and reproducibility.** The prior host gate ran out of its 1,200 seconds at test_t10_buffer. Both examples passed locally in 2.36 seconds each. Profiling found 114 SQLite context exits costing 2.74 seconds together. test_f03_atomic_upgrade exposed a related failure mode. When the second pending migration failed, version 19 remained committed over 18. One transaction per store now rolls both changes back and permits reopen at 18. The same reporting cases took 1.17 and 1.22 seconds locally. This sample cannot establish the host timeout's sole cause. Deadlines remain unchanged.
5. **Operator clarity.** Replacement now describes the single-file limit and preserved history. Field selection explains how to return from the original. Approve & Next identifies the scope of the decision. The brief warns against adding settled amounts twice. IT repair points to lookup for uncertainty. The prepared first case reached WAIT_AP in 1.76 seconds before changes and 4.47 seconds on a repeat fresh root with concurrent checks. Neither observation includes installation.

## Independent arithmetic

Offline generation `0f99ff88b8884e0eb0fa7d392f062cc5` used the [frozen inputs](../data/evaluation/manifest.json) and [answer key](../data/evaluation/labels.json). Reopening with the revised scorer retained 24 attempts per arm, three common trials and Live NOT_RUN for that Offline generation only.

- Trial s1/1 uses USD 50,000 cents, no expected finding, Limited, draw 800 above the 500 basis point threshold. Each final recommendation was approval at L1, adding one correct recommendation per arm. A and B omitted critique and stopped. Only C settled, once. On Assisted and the sampled draw 100, C waited for AP. Each arm scored 3/3 recommendations across one family.
- From 24 subtract the injected s3, 15 pre-proposal stops and five unlabeled proposals. That leaves three ordinary pairs. s2 remains in system scoring as a correct hold in each arm, despite empty scored findings against STOCK_SHORT. Validation was 3/4 and actual system matches were 1/4, 1/4 and 4/4. Review net change was (0 repairs − 0 regressions) / 3, or zero points. The injected repair stays separate.
- [test_t13_transitions](../tests/stages/test_s19_review.py) isolates the synthetic 15 repairs less five regressions over 100 pairs, or +10 points. Regression is 5/80. An additional incomplete review counts as 1/101 without adding a pair. A missing fee makes cost per net repair unknown. Offline had no provider calls. Replay adds no trials.
- The [simulator example](../examples/finance.md) assumes 12 months, $200,000 covered duplicate loss, 40% avoidable and $60,000 implementation with zero other incremental costs. Estimated gross $80,000 less $60,000 gives $20,000. No hold earns a benefit without verification. These assumptions are independent of the gallery and measured outcomes.

## Scope and limits

Reviewed the bootstrap through S24 history, schema migrations, official and synthetic inputs, reports, release tools, role checks, uploads, tool evidence, worker leases, approval basis, payment lock, journal recovery, exports and historical views. A pattern scan across 480 distinct tracked blobs found no apparent credentials or local user paths. The email-like hit in the intake tests is an invalid-domain rejection fixture. Pattern checks cannot prove absence of sensitive content. Keep the checkout private to trusted demo users. The synthetic actor switcher provides no production authentication.

See [S25 observations](progress/S25.md) for counts and browser limitations. Host acceptance requires the cumulative gate and all eleven [clean rehearsal](verification.md#release-rehearsal) checks, including renderings at both widths. The [four live Grok runs on 2026-12-21](evaluation.md#live-evaluation-2026-12-21) measured extraction grounding. Each arm had zero scored approval proposals in 23 attempts per run, so live decision accuracy is N/A. No real payment, production deployment or publication is claimed.

## Phone rehearsal repair

The first S25 host run passed 474 tests, including the standalone phone test. The separate blind assessment capture reported a 648 px document in a 390 px viewport, 8 px left margin, 13 px source and 13.33 px controls. These measurements match browser defaults. The shipped stylesheet sets zero body margin, wraps the source and applies inherited control fonts. No external requests or page errors were reported.

The capture could measure a visible form before the document finished loading. The new test_f55_layout_after_load reproduced that ordering with a pending page. The shared layout check now waits for load and rejects an absent, empty or disabled workspace stylesheet. The original geometry and privacy checks still apply. test_release_browser_blind_phone also disables the sheet deliberately, checks rejection, restores it and tests oversized controls. The host must confirm the actual timing diagnosis and rendered result with the clean rehearsal. A stylesheet failure stays visible in browser.layout.issues.

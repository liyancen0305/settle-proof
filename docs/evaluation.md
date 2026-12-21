# What did independent review change?

**Offline demonstrated controls only.** Three paired decisions stayed correct. The one repaired error was injected. No Live quality, production latency or savings estimate follows from these trials.

## Evidence and coverage

Follow the [Offline commands](verification.md#frozen-offline-comparison) in a new private directory. Under `reports/evaluation/`, `read_demo` verifies the index digests for `offline/summary.json`, `offline/cases.jsonl` and `offline/report.md`, checks identities and recomputes cells, pairs and review counts. Preserve the generation archive. Expect new run IDs and timings.

The [sanitized extract](../reports/offline-review.json) retains aggregate counts and the original file digests. Each workflow_assertions pair lists numerator then denominator. Tested code was `4dddb164dae61e0d9bbf6a1def5f48143ef51075` on 2026-12-20. Input source revision is null. Generation `2836158f1d8349ff8d63902be122d5b8` used frozen fingerprint `2a0655dd28871e27f4965c65a13a89e843f9a08b29e79d5c2f23e33a0a6dbaa0`.

- **Case Provided** covers 19 originals in 15 families. Partial inventory expectations cannot label whole decisions.
- **Synthetic** covers five trials across three families. s1 repeats a clean $500 bill under Limited unsampled, Assisted and Limited sampled. s2 has a shortage. s3 injects the missing zero.
- **Assumption** uses demo-policy-v1, clock 2026-01-05, frozen inventory, draws and waiting actors from the [manifest](../data/evaluation/manifest.json). A uses one phased agent, B specialized roles, C adds independent review. All use offline-v1 with version-one role prompts.
- **Measured** counts below cover local workflow executions. Live is NOT_RUN because no provider experiment was authorized. Live zeros describe run coverage only. Error rates and fees there are unknown.

| Mode | Arm | Status | Eligible | Attempted | Completed | Failed | Missing | Unscored | Paired |
|---|---|---|---|---|---|---|---|---|---|
| Offline | A | COMPLETE | 24 | 24 | 24 | 0 | 0 | 20 | 3 |
| Offline | B | COMPLETE | 24 | 24 | 24 | 0 | 0 | 20 | 3 |
| Offline | C | COMPLETE | 24 | 24 | 24 | 0 | 0 | 20 | 3 |
| Live | A | NOT_RUN | 24 | 0 | 0 | 0 | 24 | 24 | 0 |
| Live | B | NOT_RUN | 24 | 0 | 0 | 0 | 24 | 24 | 0 |
| Live | C | NOT_RUN | 24 | 0 | 0 | 0 | 24 | 24 | 0 |

Each Offline arm has 21 unpaired trials. Exclude s3 from ordinary scoring. Of 23 remaining, 15 stopped before proposal (14 originals and s2) and five original proposals lack decision labels. System coverage is 4/23 including the verified s2 hold. Recommendation coverage is 3/23. AB, BC and ABC each pair exactly s1 trials 1–3 on identical inputs, version, trial, policy, clock, script and draw. Three observations of one family cannot establish generalization.

## Decisions and money

| Check | A | B | C |
|---|---|---|---|
| Pre-policy recommendation matched | 3/3 | 3/3 | 3/3 |
| Validation matched | 3/4 | 3/4 | 3/4 |
| Grounded claims | 371/386 | 371/386 | 379/394 |
| Actual disposition matched | 1/4 | 1/4 | 4/4 |
| Rule intervention | 0/8 | 0/8 | 2/8 |
| Unauthorized / successful debits | N/A | N/A | 0/1 |
| Extra debits / obligations | 0/23 | 0/23 | 0/23 |
| Tool calls | 6 | 6 | 15 |
| Local elapsed P95, ms (24 completions each) | 849.3 | 836.9 | 948.3 |

P95 uses ascending rank 23 of 24 for this run only. The group mixes early stops and completed reviews, so these timings cannot isolate model overhead.

Completion includes failed checks. Each arm missed one validation check and 15 grounding checks. On s2 each arm recorded STOCK_SHORT in its blockers and stopped, but the scored findings list was empty against an expected STOCK_SHORT. The correct hold leaves that validation miss visible. All proposed L1 on s1. With review availability held constant the common policy projects AUTO_APPROVED, WAIT_AP, WAIT_AP. B minus A and C minus B show zero paired workflow difference. Actual A and B stop at REVIEW_OMITTED with zero debits. C records one simulated payment and two AP waits. All hold s2.

False approvals and rule rescues are N/A with zero applicable denominators. False rejections and unnecessary holds are each 0/3 per arm. A rescue requires a recorded rule stopping or sufficiently escalating an unsafe final proposal before human intervention. Omitted review, partial escalation, technical failure and human rescue do not qualify. The [scoring tests](../tests/stages/test_s18_evaluation.py) exercise these boundaries separately. As a Synthetic denominator example, one approval among two required rejections gives 1/2 false approvals. Blocking that approval earns 1/1. Nine rule stops plus one human stop among ten unsafe releases earn 9/10.

Within C, right→right was 3, wrong→right 0, right→wrong 0 and wrong→wrong 0. Regression was 0/3, recovery N/A, incomplete 0/8 and net change zero percentage points. Separately s3 recovered 1/1 before policy, repairing Critical decision, High amount and Low evidence errors on one $15,000 exposure. It waited for AP. Held face value is never savings.

Provider calls and known spend were zero across all 72 rows. Inference rates and cost per net correction are N/A. **Estimated** labor would use approved active minutes × dated loaded hourly rate / 60. Labor and infrastructure allocation are missing, so cost per verified closure is unknown. Historical Replay adds no trials or fees.

## Phase Two

In the December 20, 2026 smoke test, `grok-4.20-0309-non-reasoning` completed Extraction in 1,054 ms, while `grok-4.20-0309-reasoning` took 14–20 seconds per call and could reach the adapter’s 20-second client timeout.

Future authorized procedure only. No credentials, provider bounds or verified interoperability are supplied. Keep Live disabled until security and finance approve the synthetic bytes, endpoint, model access, tool schema, decoding options, output limit, total token bound including overhead, prices and finite request and spend limits.

1. Prepare one isolated smoke experiment. Copy the default manifest outside the source tree, set `include_official` false and retain only s1 trial 1. Keep all other settings unchanged. Verify the fixture digest independently. The reader still verifies local originals. Set `manifest` to the copy and compute the normalized fingerprint locally.

   ```sh
   python -c 'from pathlib import Path
   from acme.evaluation.manifest import freeze
   import sys
   print(freeze(Path(sys.argv[1]))[0])' "$manifest"
   ```

2. In an approved server process only, supply `XAI_API_KEY`, `GROK_MODEL`, `ACME_ENABLE_LIVE=1`, `ACME_LIVE_SHA256` for that synthetic file and `ACME_EXPERIMENT_SHA256` for the frozen contract. Set positive integer `ACME_EXPERIMENT_REQUESTS` to **1** for smoke, `ACME_EXPERIMENT_CENTS` to the approved ceiling and `ACME_EXPERIMENT_BOUND_CENTS` to a verified worst-case charge. Supply `ACME_EXPERIMENT_BOUND_TOKENS` covering input, output and overhead. Never guess bounds. No keys in shell history, files, browser or reports.
3. For each separately approved experiment create its private root once. Keep Offline untouched.

   ```sh
   live=$(mktemp -d)
   python main.py --evaluate --mode live --workspace "$live" --manifest "$manifest"
   ```

   Inspect `$live/reports/evaluation/live/report.md`, sibling summary and cases, and parent index. Retain the printed generation archive. Expect truncated cells for a one-request smoke. Verify response schemas, tool IDs and result correlation, usage, provider fees and redaction through authorized private inspection. Missing evidence blocks expansion.
4. The [allowance](../acme/evaluation/spend.py) reserves a full bound before each transmission across arms, retries and restarts in the same experiment.db. It retains even unresolved timeouts. With one slot consumed a retry must stop before the next charge. If another request or its full bound would exceed either cap, expect BUDGET_HOLD. To stop early terminate the runner and disable opt-in before restarting. Reconcile pending charges first. Never reset the ledger or change roots to bypass exhaustion. Reuse the exact contract and root for any approved rerun. Record interrupted attempts even without a report.
5. Only after separate approval fund equivalent frozen A/B/C trials with the same model, limits, scripts and scoring. Authorization covers one digest per experiment. Disclose unauthorized inputs, injections, missing arms, failures and budget truncation. Preserve all spend including failed calls. Keep provider-reported fees separate from dated token-price estimates. Unknown fees leave total and unit cost unknown. Recheck regressions on independently labeled held-out families, replacing tuned families. Retain critical examples and report variation and paired coverage before drawing conclusions.
6. Stop the process, remove all Live and experiment variables and credentials from its environment and restart Offline in a separate workspace. Never substitute Offline output in a Live cell.

## Release cross-check

The [final review](final-review.md) traces the Limited trial and the held shortage. The original timing sample above remains tied to its generation. The scorer now excludes explicitly unverified truth and malformed action and tier combinations from matched decisions. These remain visible in attempt and exclusion counts. See [S25 regression tests](../tests/stages/test_s25_final_review.py).

## Review boundaries

Critique runs on every invoice in the operational workflow. The Independent AI Reviewer checks approval and rejection recommendations, including eligible L1 and corrected proposals. A pre-decision hold can stop processing before a proposal exists. Failed or incomplete review cannot authorize payment. Sampling adds independent AP review after the AI check. The comparison arms below isolate the effect of review in evaluation only.

[Official receipts](gallery/index.md#official) record nine specified checks passed and ten observations without expected outcomes. The two additional [synthetic milestones](gallery/index.md#extended) track one corrected invoice. Neither group measures model accuracy.

### Live comparison template

| Arm | Status | Decision accuracy before policy | False approval rate | Mean inference cost per invoice | P95 latency |
|---|---|---|---|---|---|
| A · Single Agent | NOT_RUN | — | — | — | — |
| B · Multi-Agent without Critique | NOT_RUN | — | — | — | — |
| C · Multi-Agent with Critique | NOT_RUN | — | — | — | — |

No comparable Live trials are available. Replayed records are historical. A policy stop can prevent a debit even when a recommendation was wrong. Keep pre-policy decisions separate from enforced outcomes.

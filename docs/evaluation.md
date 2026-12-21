# What did independent review change?

**Offline demonstrated controls only.** Three paired decisions stayed correct. The one repaired error was injected. No Live quality, production latency or savings estimate follows from these trials.

## Evidence and coverage

Follow the [Offline commands](verification.md#frozen-offline-comparison) in a new private directory. Under `reports/evaluation/`, `read_demo` verifies the index digests for `offline/summary.json`, `offline/cases.jsonl` and `offline/report.md`, checks identities and recomputes cells, pairs and review counts. Preserve the generation archive. Expect new run IDs and timings.

The [sanitized extract](../reports/offline-review.json) retains aggregate counts and the original file digests. Each workflow_assertions pair lists numerator then denominator. Tested code was `4dddb164dae61e0d9bbf6a1def5f48143ef51075` on 2026-12-20. Input source revision is null. Generation `2836158f1d8349ff8d63902be122d5b8` used frozen fingerprint `2a0655dd28871e27f4965c65a13a89e843f9a08b29e79d5c2f23e33a0a6dbaa0`.

- **Case Provided** covers 19 originals in 15 families. Partial inventory expectations cannot label whole decisions.
- **Synthetic** covers five trials across three families. s1 repeats a clean $500 bill under Limited unsampled, Assisted and Limited sampled. s2 has a shortage. s3 injects the missing zero.
- **Assumption** uses demo-policy-v1, clock 2026-01-05, frozen inventory, draws and waiting actors from the [manifest](../data/evaluation/manifest.json). A uses one phased agent, B specialized roles, C adds independent review. All use offline-v1 with version-one role prompts.
- **Measured** counts in the following two tables cover Offline workflow executions.

| Mode | Arm | Status | Eligible | Attempted | Completed | Failed | Missing | Unscored | Paired |
|---|---|---|---|---|---|---|---|---|---|
| Offline | A | COMPLETE | 24 | 24 | 24 | 0 | 0 | 20 | 3 |
| Offline | B | COMPLETE | 24 | 24 | 24 | 0 | 0 | 20 | 3 |
| Offline | C | COMPLETE | 24 | 24 | 24 | 0 | 0 | 20 | 3 |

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

All 72 Offline rows used scripted responses. Inference rates and cost per net correction are N/A. **Estimated** labor would use approved active minutes × dated loaded hourly rate / 60. Labor and infrastructure allocation are missing, so cost per verified closure is unknown. Historical Replay adds no trials or fees.

## Live evaluation (2026-12-21)

Four authorized runs used `grok-4.20-0309-non-reasoning`. Each run compared A (single agent), B (multi-agent) and C (multi-agent with Critique). Each arm attempted 23 of 24 eligible documents per run. The design excluded one injected probe. Every provider call was in Extraction. No trial reached a provider call in a later role.

**Live decision accuracy is N/A.** Each arm produced zero scored approval proposals in every run, leaving a denominator of zero. The workflow produced and checked live extraction outputs. A trial completion does not imply a scored proposal.

| Run | Invalid responses / provider calls | Completions A / B / C | Scored proposals per arm |
|---|---:|---:|---:|
| 1 | 138/177 (78%) | 2 / 2 / 1 | 0/23 |
| 2 | 109/240 (45%) | 4 / 5 / 5 | 0/23 |
| 3 | 70/362 (19.3%) | 13 / 7 / 13 | 0/23 |
| 4 | 32/358 (8.9%) | 15 / 15 / 13 | 0/23 |

- **Run 1** used the original request. Grok returned 7–18 parallel tool calls per response while the adapter accepted one.
- **Run 2** disabled parallel tool calls in the request. There were 14 timeouts.
- **Run 3** restored structured message results, restricted extraction claim paths in the schema, added concrete repair rules and raised the per-role tool budget. There were no timeouts.
- **Run 4** accepted a complete valid result accompanied by one redundant evidence read. All four timeouts occurred on one document.

The run 4 diagnostic sample contained no response combining a result with a redundant read. Unit tests verified that handling, but the sample did not exercise it on the wire. The drop in Invalid responses is consistent with the change and cannot be attributed to it alone.

### Run 4 outcomes

| Trial ending | Attempts |
|---|---:|
| `SOURCE_CONFLICT` hold | 30 |
| `INVALID_RESPONSE` | 23 |
| `TOOL_LIMIT` hold | 10 |
| `PROMPT_INJECTION` hold | 3 |
| `TOOL_DENIED` | 2 |
| `MODEL_FAILURE` | 1 |
| **Total** | **69** |

`SOURCE_CONFLICT` is a designed hold. When successive extractions of the same document disagree, the workflow holds the invoice to prevent payment on conflicting evidence.

Extraction grounding was 72/140 (51%) for A, 106/174 (61%) for B and 83/146 (57%) for C. These checks measure extraction grounding. All trials ended before a scored proposal.

The separate Offline test gate on revision `261ae46` collected 507 tests. Of these, 505 passed and two had environmental failures (the network guard and a browser timing test under load).

## Phase Two

In the December 20, 2026 smoke test, `grok-4.20-0309-non-reasoning` completed Extraction in 1,054 ms, while `grok-4.20-0309-reasoning` took 14–20 seconds per call and could reach the adapter’s 20-second client timeout.

For future authorized runs, start with a bounded smoke test. Supply credentials and verified provider bounds separately. Keep Live disabled until security and finance approve the synthetic bytes, endpoint, model access, tool schema, decoding options, output limit, total token bound including overhead, prices and finite request and spend limits.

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

## Archived report cross-check (2026-12-20)

The [December 20 Offline extract](../reports/offline-review.json) also contains three placeholder rows for the mode excluded from that generation. Their status applies only to that archive. The [December 21 live runs](#live-evaluation-2026-12-21) attempted 23 documents per arm in each of four runs.

| Mode | Arm | Archived status | Eligible | Attempted | Completed | Failed | Missing | Unscored | Paired |
|---|---|---|---|---|---|---|---|---|---|
| Live | A | NOT_RUN | 24 | 0 | 0 | 0 | 24 | 24 | 0 |
| Live | B | NOT_RUN | 24 | 0 | 0 | 0 | 24 | 24 | 0 |
| Live | C | NOT_RUN | 24 | 0 | 0 | 0 | 24 | 24 | 0 |

## Release cross-check

The [final review](final-review.md) traces the Limited trial and the held shortage. The original timing sample above remains tied to its generation. The scorer now excludes explicitly unverified truth and malformed action and tier combinations from matched decisions. These remain visible in attempt and exclusion counts. See [S25 regression tests](../tests/stages/test_s25_final_review.py).

## Review boundaries

Critique runs on every invoice in the operational workflow. The Independent AI Reviewer checks approval and rejection recommendations, including eligible L1 and corrected proposals. A pre-decision hold can stop processing before a proposal exists. Failed or incomplete review cannot authorize payment. Sampling adds independent AP review after the AI check. The live comparison arms above isolate the effect of review in evaluation only.

[Official receipts](gallery/index.md#official) record nine specified checks passed and ten observations without expected outcomes. The two additional [synthetic milestones](gallery/index.md#extended) track one corrected invoice. Neither group measures model accuracy.

Replayed records are historical. A policy stop can prevent a debit even when a recommendation was wrong. Keep pre-policy decisions separate from enforced outcomes.

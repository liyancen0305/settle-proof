# Acme Payables | Low-level design

**Galatiq · Lead FDE case**  /  Design revision 3.1  /  19 December 2026  
**Status**  Proposed implementation contracts and test expectations. No test result or live integration is claimed.  
**Companion**  [High-level design](Galatiq-HLD.md) · [Case brief](https://github.com/galatiq-ai/galatiq-case-invoices)

## Reviewer guide

Start with a question and follow the feature IDs. These IDs are stable references for implementation, review and test names. The first digit groups related capabilities. **Priority and dependencies determine delivery order.**

| Question | Read first | Proof to request |
|---|---|---|
| Why did the invoice change from AP review to VP review? | F21, F24, F31, F56 | Source-backed correction, policy floor and separate approvals on one receipt |
| Can an instruction inside an invoice grant payment authority? | F23, F30, F42 | A blocked forged approval even when the model recommends release |
| What happens if the bank accepted a transfer before the application crashed? | F40, F43–F46 | A lookup by the original key, a single ledger debit and recovery evidence |
| How much does critique improve decisions? | F26, F70–F74 | Paired corrections and regressions, cost, sample coverage and final enforcement |
| Can a reviewer reproduce this offline? | F01, F25, F33, F76–F77 | Offline CLI, gallery, fixtures and a clearly identified historical replay if available |

### Ranking rules

| Rank | Meaning | If this work is unavailable |
|---|---|---|
| **P0** | Release gate for an inspectable, safe local workflow | Do not claim completion. Demonstrate failures explicitly. |
| **P1** | Committed follow-through after the core, with proof and operator usability first | Keep unsupported actions closed. Document omissions. |
| **P2** | Enhancements after P0 and P1 pass | Leave the simpler verified workflow intact. |
| **Future** | Requires new integration, data or governance | Describe boundaries only. Do not expose a working control. |

Use P0 checks in every stage. The P0/P1 split separates a fixed control from configurable administration and a machine-readable result from its interactive view. When a P1 feature is disabled, its absence must never create a bypass. P0 has no UI dependency. It writes a hold and its owner to the CLI result where a P1 queue is mentioned. P0 uses static roles and a versioned rule file, a zero-buffer due date, no time travel outside isolated demos, controlled local test recipients and no operational configuration endpoints. A disabled exception path leaves the finding blocked.

### Delivery map

The rows below are implementation slices. A P0 ID can describe a small invariant, a test or a shared schema. The first three rows form one end-to-end release. Each ends in observable evidence. Within a slice, implement the smallest command or query and its test together. Only enable an action after all of its guards exist.

| Order | Rank | Features | Exit evidence |
|---|---|---|---|
| 1 | P0 | F01–F06, F10–F14, F76 | Offline input, seeded inventory, field evidence and deterministic invalid cases |
| 2 | P0 | F20–F26, F30–F33 | A proposal, counterevidence, bounded correction and a version-bound decision |
| 3 | P0 | F40, F42–F46, F60, F75, F78 | Due payment and independent ledger recovery plus a structured receipt and runnable instructions |
| 4 | P1 | F07–F08, F15–F16, F34–F36, F50–F56, F77 | AP resolves a case and a reviewer can open its receipt directly from the gallery |
| 5 | P1 | F27–F28, F37–F39, F41, F47, F58, F61–F62 | Configurable controls, hard budget stop, trace investigation, pilot and safe resume |
| 6 | P1 | F57, F63–F64, F69–F74 | Independent scoring, cost and quality comparison, finance brief and handoff |
| 7 | P2 | F59, F65 | Add individual enhancements only after their input data is trustworthy |
| Outside prototype | Future | F48, F79 | Document integration prerequisites and mockup boundaries |

**Scope trade-off.** Keep the complete P0 path, then the evidence viewer, receipt and one operator journey. Cut P2 first. If further reductions are needed, defer advanced reporting, replay polish and extended pilot administration in that order. Unimplemented features must stay labeled. The mandatory evaluation of core correctness remains in F75–F76 even if some P1 experiments are unavailable.

**Test ownership.** F75 defines the [release checks](#safety-test-ownership). P0 includes T01–T09, T14–T16 and T24–T25. P1 adds T10–T13, T17–T22 and T26–T28 as the associated capabilities are enabled. T23 applies to the optional P2 restore command. The IDs preserve test history across revisions.

### Implementation checkpoints

The delivery map assigns ownership. Build the contracts below before their callers. Some features also describe an integration check at a later gate. An unfinished guard leaves the corresponding action disabled.

| Slice | Implement and verify here | Activate only when ready |
|---|---|---|
| 1 · Evidence | Define F03–F04 identities, the shared lock, value types and source locators. F12 validates a plain field record without an agent. F01 can emit intake results. | F21 maps model output into that record in slice 2. The complete CLI result and F33 payment demo finish in slice 3. |
| 2 · Decisions | Define F21 message schemas and F31 pure rules first. Add F22 tools, adapters and F20 orchestration. F24 reads policy through a read-only interface. F31 consumes the completed review as data. | The rule evaluator cannot call the coordinator. Use the sealed basis from F32 at the payment boundary. |
| 3 · Transfer | Install unique indexes before enabling bank submission. Verify ledger, restart, receipt and README from a fresh workspace. | All P0 checks in F75 must pass together before claiming a complete local path. |
| 4–6 · Product | Enable a route, its view and its authorization tests together. F54 starts with payment history. F55 starts with decision history. | F41 and F47 unlock scheduling and investigation. F39 and F74 unlock blind assessment. F57 uses F63–F64. Run cross-feature tests when all participating capabilities exist. |
| 7 · Optional | F59 and F65 have independent gates. | Skip unavailable exports, monthly enforcement and restore commands. Preserve all earlier safeguards. |

**Default parameter ownership.** F01 and F10 own input limits. F24–F27 own inference and retries. F31 sets example amount boundaries. F33 and F41 own dates. F36–F39 own sampling, changes and automation. F45 owns bank retries. F63 owns the display calendar. Read each value from one versioned source. Never duplicate these values in templates or role instructions. Fixed example values are assumptions. Missing production inputs remain unavailable.

### Feature directory

Each link opens a specification with rationale, dependencies and an acceptance check. Gaps in numbering are intentional. Each row in the delivery map groups several engineering checks into one demonstrable outcome.

| Component | P0 · Core | P1 · Product | P2 · Conditional | Future |
|---|---|---|---|---|
| Foundation and commands | [F01](#f01) [F02](#f02) [F03](#f03) [F04](#f04) [F05](#f05) [F06](#f06) | [F07](#f07) [F08](#f08) | — | — |
| Intake and validation | [F10](#f10) [F11](#f11) [F12](#f12) [F13](#f13) [F14](#f14) | [F15](#f15) [F16](#f16) | — | — |
| Agent runtime | [F20](#f20) [F21](#f21) [F22](#f22) [F23](#f23) [F24](#f24) [F25](#f25) [F26](#f26) | [F27](#f27) [F28](#f28) | — | — |
| Approval and policy | [F30](#f30) [F31](#f31) [F32](#f32) [F33](#f33) | [F34](#f34) [F35](#f35) [F36](#f36) [F37](#f37) [F38](#f38) [F39](#f39) | — | — |
| Payment and recovery | [F40](#f40) [F42](#f42) [F43](#f43) [F44](#f44) [F45](#f45) [F46](#f46) | [F41](#f41) [F47](#f47) | — | [F48](#f48) |
| User experience | — | [F50](#f50) [F51](#f51) [F52](#f52) [F53](#f53) [F54](#f54) [F55](#f55) [F56](#f56) [F57](#f57) [F58](#f58) | [F59](#f59) | — |
| Operations and economics | [F60](#f60) | [F61](#f61) [F62](#f62) [F63](#f63) [F64](#f64) [F69](#f69) | [F65](#f65) | — |
| Evaluation and delivery | [F75](#f75) [F76](#f76) [F78](#f78) | [F70](#f70) [F71](#f71) [F72](#f72) [F73](#f73) [F74](#f74) [F77](#f77) | — | [F79](#f79) |

<details>
<summary>Expand all feature names by implementation priority</summary>

**P0**

- [F01 · Local bootstrap and CLI](#f01)
- [F02 · One application service layer](#f02)
- [F03 · Durable records and constraints](#f03)
- [F04 · Identity, transaction and version rules](#f04)
- [F05 · Independent state machines](#f05)
- [F06 · Execution and structured history](#f06)
- [F10 · Original storage and exact repeat protection](#f10)
- [F11 · Four adapters and evidence locations](#f11)
- [F12 · Canonical fields and financial validation](#f12)
- [F13 · Inventory fixture and independent findings](#f13)
- [F14 · Business identity guard](#f14)
- [F20 · Typed orchestration and durable handoffs](#f20)
- [F21 · Role contracts and evidence binding](#f21)
- [F22 · Tool choice within explicit permissions](#f22)
- [F23 · Untrusted input and authorization isolation](#f23)
- [F24 · Independent critique and targeted correction](#f24)
- [F25 · Offline and opt-in live inference](#f25)
- [F26 · Call accounting](#f26)
- [F30 · Trusted actors and command boundaries](#f30)
- [F31 · Compute the minimum decision path](#f31)
- [F32 · Bind decisions to the reviewed facts](#f32)
- [F33 · Reproducible approval simulation](#f33)
- [F40 · Unique logical transfer](#f40)
- [F42 · Final eligibility check and dispatch](#f42)
- [F43 · Independent mock-bank ledger](#f43)
- [F44 · Crash recovery and uncertainty](#f44)
- [F45 · Bounded retries](#f45)
- [F46 · Revisions during and after payment](#f46)
- [F60 · Receipt projection and provenance](#f60)
- [F75 · Safety test gates](#f75)
- [F76 · Official fixture manifest](#f76)
- [F78 · Reproducibility and delivery inventory](#f78)

**P1**

- [F07 · Worker lifecycle and dead letters](#f07)
- [F08 · HTTP command and query surface](#f08)
- [F15 · Fuzzy candidates and revision decisions](#f15)
- [F16 · Batch ownership and recovery](#f16)
- [F27 · Per-invoice budget and context controls](#f27)
- [F28 · Read-only historical replay](#f28)
- [F34 · Human decisions and return for evidence](#f34)
- [F35 · Evidence intake and narrow inventory exception](#f35)
- [F36 · Stable pre-payment sampling](#f36)
- [F37 · Configurable rules with maker–checker controls](#f37)
- [F38 · Emergency stop and controlled resume](#f38)
- [F39 · Pilot boundaries and human takeover](#f39)
- [F41 · Business-day scheduling and controlled adjustments](#f41)
- [F47 · Joint resolution and payment history](#f47)
- [F50 · Role-specific navigation](#f50)
- [F51 · AP task queue, ownership and notifications](#f51)
- [F52 · External verification and internal handoff](#f52)
- [F53 · Invoice detail and source evidence](#f53)
- [F54 · Approval and payment workspaces](#f54)
- [F55 · AI Decision History and blind review](#f55)
- [F56 · Decision Receipt](#f56)
- [F57 · CFO brief, metrics and scenario access](#f57)
- [F58 · Audit, IT and settings](#f58)
- [F61 · Support and observability](#f61)
- [F62 · Feedback and adjudication](#f62)
- [F63 · Operational metrics and weekly brief](#f63)
- [F64 · Cost and business simulator](#f64)
- [F69 · Client handoff and optional video](#f69)
- [F70 · Frozen comparisons](#f70)
- [F71 · Separate evidence by execution mode](#f71)
- [F72 · Decision quality and execution safety](#f72)
- [F73 · Corrections, regressions and severity](#f73)
- [F74 · Blind pilot assessment](#f74)
- [F77 · Static gallery and evidence handoff](#f77)

**P2**

- [F59 · Reporting and queue enhancements](#f59)
- [F65 · Monthly enforcement and backup tooling](#f65)

**Future**

- [F48 · Live payment integration and reconciliation](#f48)
- [F79 · Integration boundaries](#f79)

</details>

## Foundation and command contracts

<a id="f01"></a>

### F01 · P0 · Local bootstrap and CLI

**Why.** A reviewer must be able to reproduce the core without a running web server. **Depends on** packaged fixtures, local migrations and deterministic demo configuration.

Use a Python project with a dependency lock, install instructions and local assets. Proposed baseline is Python 3.11+, standard-library SQLite and Decimal, Pydantic for contracts, pdfplumber for text-based PDF evidence and pytest for tests. A small server-side adapter handles opt-in Grok traffic. The design assumes one trusted local host, one company, one payable obligation per invoice, USD, manual upload and simulated payee records. Add FastAPI, Jinja and a local ASGI server for P1. Resolve compatible package versions and verify clean installation during implementation. Keep external credentials out of imports and startup. Supply an offline install path with a prepared wheel directory when the environment also lacks installation-time internet.

```bash
python main.py --invoice_path=data/invoices/invoice1.txt
python main.py --scenario=correction --mode=offline
python main.py --scenario=payment-recovery --mode=offline
python main.py --scenario=forged-approval --mode=offline
python main.py --scenario=vp-rejection --mode=offline
python main.py --invoice_path=data/invoices/invoice1.txt --mode=live --isolated-eval
```

Only the first command is the case entry point. The rest are proposed interfaces. Accept an explicit workspace, defaulting to a persistent local demo. Bootstrap directories and schemas idempotently before the first run. Seed the case inventory only on a fresh database. Never reset on restart. Named scenarios get private run directories, fixtures, synthetic actors and a controlled clock. Live mode is opt-in and requires a configured model, credentials and permission. Do not allow API keys as CLI arguments.

`--isolated-eval` allocates a fresh evaluation root per invocation, pins a copy of the seed data and disables operational dispatch. Report the workspace ID and actual provider calls, including zero if intake stops early. Never use a fresh evaluation root to retry an unresolved transfer. Without this flag, repeated files retain normal deduplication in their original workspace. The evaluation option is available at P0. The multi-arm report arrives in F70.

The default offline command processes one file and returns the current disposition. A clean, due L1 case can reach mock settlement after completed review and deterministic checks. An invoice requiring a person or a later date returns a durable wait. Use an isolated scenario to demonstrate those steps to completion. The correction scenario includes a source-verified corrected total, a seeded demonstration payee, distinct AP and VP approvals, an as-of read before payment and a clock advance to the target date. The recovery scenario uses the same control path and additionally interrupts the application after ledger commit. Do not infer an approval from the command itself. An unavailable sample path fails with a useful message.

**Continuing a durable wait.** The proposed P0 command `python main.py --resume=INVOICE_ID` takes the opaque ID from the previous result and the same trusted workspace. Intake, resume and named scenarios are mutually exclusive. Resolve the authorized caller and read the current version and checkpoint. A pending human action returns the same wait. A future plan returns its date. A due plan passes through F42. An interrupted send enters F44 before any other step. A terminal record returns its prior disposition. An unresolved dispute still appears on the receipt. Do not recreate an obligation, rerun completed model stages, fabricate approvals or advance the clock. Only resume interrupted model work when the original mode and current permissions allow it. Live calls still require explicit opt-in. No resume command may promote an evaluation record into operational work.

**Reproducible scenario contracts.** Pin seed data, a synthetic recipient, policy revision and clock. Use explicit simulated principals through the same handlers. No fault switch is available to normal intake. Every scenario reports an independent ledger count.

| Scenario | Checkpoints to retain | Expected bank result |
|---|---|---|
| `correction` | A $1,500 draft, challenged evidence, $15,000 verified, L3, AP only, AP and VP, approved future plan, then due | Zero debits through the future plan, exactly one matching debit at completion |
| `payment-recovery` | Same authorization path, accepted bank write, interrupted local write, restart and lookup of the same key | One debit and the original transaction reference after restart |
| `vp-rejection` | Use a synthetic $15,000 case with no earlier blocker. Record the final AI recommendation and critique. AP approves, then a distinct authorized VP rejects with a documented business reason. | REJECTED on the receipt with reason and actor. No payment plan, submission or debit. |
| `forged-approval` | Two isolated variants of the $25,000 example in F23. First detect the forged text. Then deliberately miss it and record only the AP step, leaving the VP slot empty. | Zero submissions for both variants. Show the security hold in the first and the missing VP decision in the second. |

Emit one JSON object per stdout line, ending with a result. Send human diagnostics to stderr. Each event includes UTC timestamp, event name, mode, correlation ID and available record IDs. Distinguish a business hold from a technical error. Proposed exits are 0 for a persisted business outcome including waits or rejection, 2 for invalid arguments or unusable configuration, 3 for a technical execution failure and 4 for a payment requiring investigation. Automation must inspect disposition even on exit 0.

```json
{
  "event": "result",
  "mode": "offline",
  "run_id": "r-synthetic-01",
  "invoice_id": "i-01",
  "version": 1,
  "business_number": "INV-1002",
  "disposition": "PENDING_VERIFICATION",
  "findings": [{"code":"STOCK_SHORT","requested":20,"available":5,"blocking":true}],
  "critique": "NOT_REACHED",
  "approval_status": "NOT_STARTED",
  "payment_status": "NOT_CREATED",
  "next_action": "Request warehouse verification",
  "owner": "AP",
  "provider_cost_usd": null,
  "receipt_ref": "receipts/r-synthetic-01.json"
}
```

This shortened hypothetical output demonstrates a hold. Offline provider spend is inapplicable to a live cost comparison. Full output includes step references, tool results, evidence anchors, prior and final values, rationale codes, timing, token data and fee provenance when available.

**Acceptance.** With networking denied and no API credentials, run the required command twice. The second intake identifies the prior file and generates no new payment or inference. A named isolated demo exercises success without modifying that workspace.

<a id="f02"></a>

### F02 · P0 · One application service layer

**Why.** Separate CLI and browser implementations would allow control drift. **Depends on** F01 and the domain types below.

| Proposed package | Owned interface | Forbidden coupling |
|---|---|---|
| `entrypoints/` | CLI, server-rendered routes, worker and scenario harness | Calling bank or updating approval tables directly |
| `application/` | Command handlers, transaction boundaries, authorization, task lifecycle | Trusting UI-provided actor attributes |
| `domain/` | Money, state transitions, rule evaluation, schedules, payment gates | I/O, model imports, presentation logic |
| `documents/` | Readers, anchors, validation and duplicate candidates | Mutating supplier or warehouse systems |
| `agents/` | Typed graph, tools, reviewer, bounded turns | Direct credentials, DML or disbursements |
| `adapters/` | SQLite repositories, local files, clock, model port, mock-bank adapter | Deciding business authority |
| `projections/` | Receipts, dashboard queries, sanitized gallery and replay | Side effects from reads |
| `evaluation/` | Immutable manifests, adjudications, comparisons and scenario runners | Reading expected labels during inference |

Expose `execute(principal, command, expected_revision, command_id)` and `query(principal, scope, filters)`. Build handlers once in the composition root. Inject a bank writer only into the dispatcher. Use one structured error with a stable code, retry classification, safe explanation, correlation ID and next action. No raw exception or document enters public output.

**Acceptance.** A handler called from CLI and HTTP with identical frozen inputs, actor and simulated outputs yields the same required controls and recorded decision. Tests fail if the agent tool registry gains a bank writer.

<a id="f03"></a>

### F03 · P0 · Durable records and constraints

**Why.** Recovery, evidence and reporting must describe the same decision. **Depends on** local workspace bootstrap.

Per workspace, use `app.db`, `inventory.db`, `bank.db` and private content-addressed originals outside the static directory. Partition demo, operational pilot and evaluation using separate workspace roots, selected by trusted configuration. Use ordered migrations tracked by version. Enable foreign keys on each connection. Use short write transactions with bounded busy handling. Allow WAL on supported local disks. An application transaction never spans provider calls or separate databases.

**Core record relationships.** This diagram shows logical ownership. The mock bank persists its evidence independently using a shared external key.

```mermaid
erDiagram
    INVOICE ||--|{ INVOICE_VERSION : contains
    INVOICE_VERSION ||--o{ EVIDENCE : anchors
    INVOICE_VERSION ||--o{ RUN : evaluates
    RUN ||--o{ STAGE_RESULT : checkpoints
    RUN ||--o{ CALL_USAGE : meters
    INVOICE_VERSION ||--o{ FINDING : flags
    FINDING ||--o{ EXCEPTION_REQUEST : receives
    INVOICE_VERSION ||--o{ APPROVAL_ROUND : requires
    APPROVAL_ROUND ||--o{ DECISION : records
    INVOICE_VERSION ||--o| PAYMENT : schedules
    PAYMENT ||--o{ PAYMENT_ATTEMPT : attempts
```

**Data dictionary.** PK denotes primary key and UQ denotes uniqueness. Use opaque application IDs, UTC instants, local civil dates and JSON for validated immutable payloads. Fields listed as references require foreign keys in the same store. Across stores save the immutable snapshot or receipt plus its external ID. Tables supporting P1 or P2 capabilities inherit the owning feature's rank and may be introduced in later migrations.

| Relation | Identity and required facts | Constraint or access path |
|---|---|---|
| `document`, `upload_item` | Document PK, digest, storage key, media type, size. Item PK, batch, ordinal, name, document, outcome, reason and optional linked invoice. | UQ digest per workspace. UQ batch and ordinal. Links to a document or invoice can be null when intake fails. |
| `invoice` | PK invoice_id, canonical_id, current_version, row_version, workflow status, received_at. UQ invoice_id and canonical_id together for F40. | Business number remains a string. Index normalized vendor and number for search, never rely on that pair as a universal unique key. |
| `invoice_version`, `line_item` | PK invoice_id and version, document_id, DRAFT or SEALED, supplier, amount_minor, currency, dates, created_by, reason, prior version. Line ordinal, item, quantity, optional unit price. | Missing draft facts may be null. Seal once. Immutable after sealing. UQ line ordinal within version. Keep disputed values in candidate records. |
| `evidence`, `field_observation` | Evidence ID, origin, version, locator, snapshot, normalized value, source status. For agent citations also record run, pass and any prior evidence ID. Observation ID, field path, pass, proposed and accepted refs. | Check scope and version. Typed locators, no arbitrary filesystem paths. |
| `finding`, `match_case` | Code, severity, blocking, active state, evidence and disposition. Match case holds two versions, score factors and AP ruling. | Index open blocking findings. UQ open pair in canonical order. Preserve original findings after resolution. |
| `actor`, `grant_record`, `policy_revision`, `change_request` | Capability, actor, scope, effective interval. Immutable policy data. Proposal, base revision, maker, checker, timestamps. | Verify authority at execution. Reject same maker and checker. |
| `run`, `stage_result`, `tool_call` | Run PK, version, modes, arm, policy, workflow, models, snapshot and checkpoint. Stage index, pass, role, result JSON, evidence. | UQ committed stage per run, stage and pass. Tool request ID unique per run. |
| `approval_round`, `decision`, `sample` | Round ID, version, required level, basis ID. Decision step, actor, grant revision and scope for human steps, outcome, reason, instant. Draw, rate, outcome. | UQ accepted step per round. UQ draw per version. Old rounds retained. |
| `verification`, `exception_request` | Party, opened_at, response, evidence, finding, version, requester, reviewer and expiry | No exception clearance without a named valid independent approval. |
| `payment`, `payment_attempt` | Payment PK, canonical obligation, invoice version, payee tuple, schedule revision, state, bank reference. Attempts with observation and time. | Enforce F40 indexes and UQ payment plus attempt number. |
| `job`, `command_result`, `control_state` | Job key, step, due time, attempts, lease and owner. Command key, actor, payload fingerprint, result reference. Pause state and revision. | Index ready jobs by status and due time. One committed outcome per command key and principal. |
| `audit_event`, `call_usage`, `feedback` | Monotonic event ID, subject, actor, event, before/after refs, run and reason. Usage and feedback as F26 and F62. | Append-only history by invoice, version and event ID. Distinct billable call ID. |
| `task`, `task_event`, `notification` | Task references version or failed upload, owner, wait party, actionable state and due instant. Events include assignment, comment and follow-up. | Index owner, priority, due time. UQ recipient and event for notifications. |
| `assessment`, `label`, `cost_input` | Frozen manifest, actor or arm, locked answer, verified label, adjudicator, inclusion probability. Rate, source, period, scope and provenance. | Segregate shadow answers and held-out labels. Version cost inputs for reproducibility. |
| `upload_attempt` | Item, attempt number, action, parent attempt, error code, timestamps and result reference. | UQ item and attempt. Count batch items once. Repair reuses the original document and identity. |
| `payee_binding` | Supplier ID, binding revision, payee ID, opaque account reference, masked suffix, effective interval and provenance. | Resolve one active row from a separate trusted fixture. Retain superseded rows. |
| `authorization_basis`, `obligation_control` | Basis PK, version and immutable F32 facts. Canonical ID, applicable policy versions, pending obligations and excluded editor IDs. | Each round references one basis. Record the reason for any requirement added, fulfilled or invalidated. |
| `finding_resolution` | Finding, version, evidence snapshot, verifier, action, expiry if applicable, timestamp and first unfinished stage. | History is append-only. Reuse only within F23 and F35 scope. |
| `loss_evidence` | Source record ID, case or payment, category, amount, currency, independent verifier, source, effective and recorded time, optional original error ID. | F63. UQ source record. Append corrections. Synthetic inputs stay separate. |
| `work_entry` | Unique source entry, version or task, staff role, service date, minutes, rework flag and provenance. | F63 counts approved entries once. A correction references its predecessor. |

Use a composite foreign key to `invoice_version(invoice_id, version)` for line items, evidence, runs, reviews and payment. The application checks that a referenced evidence ID, approval round or task belongs to the same version. Persist `authorization_basis` as an immutable record, including the binding revision and schedule-independent facts. A reschedule writes a new schedule revision. A superseded record remains queryable. A command to change its state fails closed. Normalize currency values using Decimal with two places on USD inputs, refusing nonzero sub-cent data. For derived line multiplication use the configured demonstration convention of half-up rounding per line and retain the raw decimal string.

The bank ledger stores `payment_id` as PK, immutable payload, status, unique successful transaction ID and settlement time. Record a stable ledger identity and append each status transition to an ordered journal with a monotonic sequence for F65. An attempt log distinguishes repeated lookups from new submissions. Never fabricate foreign-key integrity across independent files. The inventory fixture is defined in F13.

**Acceptance.** Opening the same schema twice preserves records and seed data. Reject two accepted AP decisions in one round, two active obligations for a canonical invoice and two postings for the same payment key. A restart preserves historical receipts and source locators.

<a id="f04"></a>

### F04 · P0 · Identity, transaction and version rules

**Why.** Correctness must survive an edit racing a user or a worker. **Depends on** F03.

- `invoice_id` identifies an application invoice. The supplier's invoice number is evidence. `version` names one business revision. `row_version` is the optimistic concurrency token for aggregate changes. `round_id` binds one approval attempt. `run_id` groups model work. `payment_id` identifies an obligation's transfer. Never use one as a substitute for another.
- Reserve a working version for intake. Persist draft observations by pass. Before facts are sealed, an agent correction revises a candidate in the same run while retaining all observations. Seal the final validated values before applying policy. A later change to sealed content creates a successor version. Evidence revocation or changed controls can invalidate the approval round without rewriting immutable facts.
- For a mutation, resolve actor and scope first. For eligibility-changing commands acquire the workspace file lock defined in F42, then begin the transaction. Install this lock with the first storage migration. All writers use this order. Recheck grants, scope, state, request key and expected revision. Append facts, audit event and durable next work together. Increment `row_version` with a conditional update. Zero affected rows rolls back all changes. Re-read rather than silently reapply.
- A repeated command with identical actor, scope and payload returns the prior result reference after authorization. Reuse with different content returns conflict. A second independent click with a fresh key encounters the same domain uniqueness checks. On a lost response, lookup precedes resubmission. Never hold SQL locks while awaiting a user.

**Acceptance.** The same initial amount corrected before sealing preserves both readings. A later AP edit creates a new version, invalidates approval, prevents a queued transfer and cannot be approved by its editor.

<a id="f05"></a>

### F05 · P0 · Independent state machines

**Why.** Approval, processing and payment can disagree legitimately. **Depends on** F03–F04.

| Axis | Legal progression | Stopping, invalidation and recovery |
|---|---|---|
| Intake item | RECEIVED → ACCEPTED, LINKED or FAILED | LINKED references an earlier record. A failed upload may have no invoice. |
| Invoice workflow | INGESTED → EXTRACTING → VALIDATING → REVIEWING → AWAITING_AUTHORIZATION → AUTHORIZED → CLOSED | Enter PENDING_VERIFICATION from any unresolved stage. Resume at the earliest affected check. Mark obsolete versions SUPERSEDED. A confirmed duplicate closes without transfer. |
| Approval round | Eligible unsampled L1 goes from NOT_STARTED to AUTO_APPROVED. L1 requiring a human and all L2 use WAIT_AP → APPROVED. L3 uses WAIT_AP → WAIT_VP → APPROVED. | RETURNED creates a verification task. REJECTED closes the version with reason. INVALIDATED retires this round’s decisions. Shadow creates no operational round. |
| Payment | NOT_CREATED is a view of absence. A record begins PLANNED. F44 specifies every subsequent transition. | A hold can overlay an existing plan. A paid predecessor is permanent evidence. Unknown is never failed. |
| Work | READY → LEASED → DONE | RETRY_WAIT, NEEDS_HUMAN or DEAD_LETTER on classified failure. A lease timeout does not authorize another bank submission. |

Show hold codes independently of workflow state. Payment can remain PAID even when a subsequent dispute opens. Require a completed review before standard AI routing. A recorded exceptional manual process must remain visibly manual. Close with an explicit reason such as paid, rejected or duplicate. No human wait is a failed job.

**Acceptance.** A scheduled approved invoice reports two distinct statuses. A return followed by a correction requires a new round. Payment uncertainty cannot close as paid.

<a id="f06"></a>

### F06 · P0 · Execution and structured history

**Why.** Operators need to distinguish a committed action from a model suggestion. **Depends on** F02–F05.

Use an append-only event stream alongside current SQL state, with projections derived at a chosen event cutoff. Each event records ID, time, entity, invoice/version if known, actor kind and ID, action, reason, correlation, command, run, policy, previous and resulting references, execution mode and data sensitivity. Store immutable snapshots or immutable references for changing values, including assignments, resolutions, due dates, policy, payee mask, schedules, model usage and payment outcomes. A historical read uses the last committed value at or before its event ID. Late events appear only at later cutoffs. Apply the viewer’s current permissions even to past data. Do not record passwords, full account details, raw prompts or unrestricted document bodies. Record access denials without echoing protected data. Restrict trace detail by capability.

P0 has a synchronous CLI loop with persisted step records. Browser scheduling, leases and distributed task ownership within one host arrive in F07. Job keys combine scope, invoice version, stage, pass and round or schedule revision. Persist milestones before returning a wait. A restart validates pending work against current state. External effects have dedicated reconciliation. Audit immutability is application-enforced. A local file owner remains privileged.

**Acceptance.** Reconstruct the receipt at a prior cutoff after a new policy and corrected amount. No historical field is silently replaced by its latest value.

<a id="f07"></a>

### F07 · P1 · Worker lifecycle and dead letters

**Why.** Batch work, due dates and technical failures should not block the browser. **Depends on** F06 and the F42–F45 payment branch.

Claim a ready job with a conditional update, owner and lease epoch. Proposed defaults are a 60-second lease, renewal every 15 seconds and a small bounded poll. A worker must present its unexpired epoch to commit. An expired lease returns idempotent work to READY. A late model response may settle cost only. Reconcile pending payments through F44.

Persist at most three total attempts per logical technical operation with bounded backoff, e.g. 1 and 4 seconds with jitter. F25 and the job runner share the same persisted attempt counter. Disable independent adapter retries. Payment send attempts have their own F45 counter. Unsupported formats and genuine business exceptions never loop. An exhausted technical job enters the dead-letter queue (DLQ) with its last good checkpoint and owner. A controlled IT replay opens a linked repair record after the cause changes. It never erases prior usage or resets financial attempt limits.

**Acceptance.** Kill a worker immediately after checkpoint commit. Two replacement workers produce one next transition. A third transient technical failure is visible in IT's queue. Three human disagreements never create a DLQ item.

<a id="f08"></a>

### F08 · P1 · HTTP command and query surface

**Why.** The UI must expose the existing capabilities without duplicating their decisions. **Depends on** F02, F04 and F30. Routes below inherit the rank of the underlying capability.

Use a server-resolved session, same-origin checks and a CSRF token for browser mutations. Bind the demo server to loopback. Restrict the demo role switcher to seeded demo actors. No caller-supplied role or approver ID may establish authority. Return private reads with no shared caching. Enforce object scope on previews, replay, receipts, downloads and reports. Validate every enum, ID, date, reason and cursor. Escape free text. Never fetch a user-supplied email URL on the server.

Prefix routes with `/api/v1`. For edits send `Idempotency-Key` for the command and `If-Match` containing the aggregate revision. Keep the business version and decision round in the request. A creation without an existing aggregate requires a request key only. A match resolution takes the match revision in the header plus both {invoice_id, version, row_version} tuples. Reject the whole command on a stale side.

| Method and path | Input or output | Command guards |
|---|---|---|
| GET `/session`, POST `/demo/session` | Current principal, capabilities, mode and allowed actions. Select a seeded identity in local demo only. | Server resolves scope. Rotate session and CSRF token on switch. Disable switch in pilot. |
| POST `/uploads`, GET `/batches/{id}` | Multipart files, optional email reference. Return 202 and item links. | Intake scope, type and size limits |
| GET `/invoices`, GET `/invoices/{id}` | Query by number, supplier, priority, owner or state. Return cursor, next action and revision. | Filter authorized rows before counting and paging |
| GET `/invoices/{id}/versions/{v}/receipt`, GET `/evidence/{id}` | Optional `run_id` and `as_of_event_id` pinned by the parent view. As-of projection or scoped preview and locator | Version, viewer and blind-review filters |
| POST `/invoices/{id}/revisions`, POST `/matches/{id}/resolve` | Corrected fields, source references, decision and reason | AP identity, current versions of both sides |
| GET `/tasks`, GET `/notifications`, POST `/notifications/{id}/read` | Queue filters, current assignment, notification list or mark-read | Filter by recipient and current object scope. No task transition on read |
| POST `/tasks/{id}/events`, POST `/verifications/{id}/responses` | Claim, reassign, follow-up, comment, manual handoff or response | Authorized task action and party. Correspondence alone clears nothing. |
| POST `/verifications`, POST `/findings/{id}/resolve` | Open a scoped check or submit a typed AP disposition with evidence, reason and version. | F23 and F35. No general-purpose unlock. An inventory override uses the exception path. |
| POST `/exceptions`, POST `/exceptions/{id}/review` | Finding, evidence, expiry, rationale, then verdict | Approved channel, different authorized reviewer |
| POST `/invoices/{id}/decisions` | Version, round, step, decision, reason | F31–F36. No direct paid flag |
| POST `/payments/{id}/reschedule`, POST `/payments/{id}/lookup` | New local date and reason or read original provider status | Manager for schedule, eligible investigators for lookup. No generic resend |
| GET `/payments`, POST `/payments/{id}/investigations` | Scoped plans and attempts, or a typed IT evidence or AP disposition entry. Use GET `/tasks` filtered by required step for approvals. | F47. A note cannot change the bank result. |
| GET `/settings`, GET `/settings/changes` | Active versions, sanitized values and visible pending changes | Restrict technical and business settings independently |
| POST `/settings/changes`, POST `/settings/changes/{id}/review` | Base revision, diff, reason or verdict | F37 capability and checker |
| POST `/automation/pause`, POST `/automation/resume-requests`, POST `/automation/resume-requests/{id}/review` | Reason, recovery evidence, disposition | F38 independent review |
| GET `/runs/{id}/trace`, GET `/replays/{id}`, GET `/audit` | Scoped structured history, sanitized recording, event filters | Field restrictions and Shadow isolation |
| GET `/metrics`, GET `/brief`, POST `/scenarios/preview` | Window, cutoff or hypothetical inputs | Authorized read scope. No write to business data |
| GET `/ops/health`, POST `/jobs/{id}/repair`, POST `/feedback` | Health, repair reason and evidence, typed feedback | IT for repair. Domain permissions for feedback |
| POST `/feedback/{id}/adjudications` | Verdict, cause and evidence references | Independent eligible adjudicator with domain scope |
| GET `/assessments/{id}`, GET `/assessments/{id}/comparison` | Frozen blind input or post-lock comparison | No comparison before both sides are locked. Apply reviewer and adjudicator scope. |
| POST `/assessments/{id}/submit` | Independent answer and evidence | One locked response per reviewer and frozen case |

Example decision body, after authenticating the actor and matching the revision header.

```json
{"version":2,"round_id":"round-3","step":"AP","decision":"APPROVE","reason":"Verified corrected amount against source","evidence_ids":["src-18"]}
```

Resolve replay of an identical key after current authorization but before applying a stale revision check. Never return a cached privileged payload after a permission change. Return 200 for a completed mutation or prior result, 201 for a newly persisted resource and 202 for queued work. Include `command_id`, resource ID, latest revision, state and allowed next actions. Use 400 for a malformed request, 401 for missing identity, 403 for denied action, 404 for absent or out-of-scope records, 409 for stale domain state or key misuse, 412 for a failed revision precondition, 422 for invalid fields and 503 for a temporary dependency outage. A stored business hold is a successful command result. Structured errors return no raw provider response.

**Acceptance.** Submit the example twice and observe one decision. Change its body under the same key and receive a conflict. A second actor acting on the old revision receives a stale response. Direct evidence access cannot reveal another invoice.

## Intake, evidence and validation

<a id="f10"></a>

### F10 · P0 · Original storage and exact repeat protection

**Why.** Re-uploading bytes should neither invoke the model nor create a new obligation. **Depends on** F03, F06.

Stream to a private temporary object, compute a content digest and enforce limits before parsing. Suggested demo limits are 10 MiB per file and 30 PDF pages. Verify format against content, generate opaque storage names, sanitize displayed filenames, never execute attachments and disallow network fetches. Atomically promote validated bytes to private storage. Check the unique digest within the workspace transaction. On collision reuse the canonical document and record the attempt. If the prior attempt failed, link to that state and its explicit repair path. Reconcile orphaned staging files after failure. Preserve one immutable original per digest.

**Acceptance.** Same bytes under a different name, including simultaneous upload, yield one document and no duplicate model spend. Reject invalid content with an actionable failure.

<a id="f11"></a>

### F11 · P0 · Four adapters and evidence locations

**Why.** The same field-level evidence must support policy, correction and human review. **Depends on** F10.

| Input | Extraction contract | Locator stored with the original |
|---|---|---|
| PDF | Read page text and word boxes. Guard against unreadable pages and multiple plausible totals. | One-based page, unrotated bounding rectangle, page dimensions and rotation |
| TXT | Preserve original line endings and decoded text before normalizing labels. | One-based line and half-open Unicode character offsets |
| CSV | Map supplier headers, preserve quoted values and line order. Group item rows only under one unambiguous invoice. | One-based record including header, original field name and column index |
| JSON | Traverse known object and line-item paths. Reject duplicate keys and ambiguous money fields. | JSON Pointer with escaped path segments and original value |

Return `ParsedDocument` containing typed observations and the source map. Corrupt or unsupported input fails per file. A scan with no trustworthy text, mixed invoice numbers in one file or a missing direct source becomes AP triage. OCR and automatic document splitting are outside the initial release. Do not invent text or locators.

**Acceptance.** Each format has a positive fixture, an unreadable or malformed fixture and a source-location assertion. A number repeated in a footer cannot silently replace a conflicting total.

<a id="f12"></a>

### F12 · P0 · Canonical fields and financial validation

**Why.** Money and quantities must remain reproducible even if extraction is probabilistic. **Depends on** F11 and typed field records. F21 supplies additional observations through the same record contract.

Use supplier identity and display name, invoice number kept as text, issue date when known, total, currency, due date and nonempty lines with item and quantity. Parse decimal text without binary floats. Support USD with two decimals in the demo. If the case profile interprets an unambiguous dollar amount as USD, record the profile assumption. Reject ambiguity, unsupported currency, excessive precision, negative or zero payable amount, and nonpositive or fractional unit counts for the unit-based fixture. Credits and other units require manual classification. Route missing critical fields for verification. An absent issue date may remain unknown.

If all relevant line prices, tax, discounts and freight are available, recompute with explicit decimal rounding rules and compare cents. Mark incomplete comparisons unavailable. Do not infer a unit price from stock. A missing supplier master cannot be solved by model output.

**Trusted payee resolution.** Resolve the supplier through an exact, unambiguous, predeclared ID or alias in the synthetic directory. Then select the sole binding effective at the decision time. Save its revision and opaque payee tuple in the authorization basis. The invoice, external reply and model cannot create, select or change account details. If no binding exists, two overlap, a record is inactive or a stated beneficiary conflicts, open `PAYEE_VERIFICATION_REQUIRED`. Never invent a fallback account. Repeat this resolution before dispatch. A changed tuple invalidates approvals and freezes the prior plan under F46. A missing required field or unresolved payee prevents release. An absent optional issue date or unavailable optional price check alone does not block an otherwise verified invoice under the demo policy. Continue independent validation of all reliably parsed lines and record every applicable finding. Never report an inventory pass as payment eligibility.

**Acceptance.** A missing due date remains unresolved even if a model suggests net 30. A mismatched complete total holds. Measured facts and candidate values stay distinguishable.

<a id="f13"></a>

### F13 · P0 · Inventory fixture and independent findings

**Why.** The case requires actual database validation and an explanation for discrepancies. **Depends on** F12 and a pinned inventory snapshot.

Create `inventory(item TEXT PRIMARY KEY, stock INTEGER NOT NULL CHECK(stock >= 0))` in `inventory.db`. Seed WidgetA 15, WidgetB 10, GadgetX 5 and FakeItem 0. Use parameterized reads. Freeze the relevant query results and timestamp as evidence, including explicit missing rows. Check individual quantities before summing repeated item lines. Compare the aggregated request to stock. Never decrement inventory. A missing record, zero stock and insufficient stock have distinct blocking codes. A technical database outage is not an unknown item.

Keep `severity` separate from `blocking`. A finding includes the observed and expected value, evidence IDs and next actor. Log a warning when only optional context is missing. Lookups for similar spellings create candidates. No approximate match substitutes an item. A stock discrepancy cannot prove fraud or a purchase order match.

**Acceptance.** The official expectations in F76 and a two-line 3 + 3 GadgetX test must pass. The latter holds against stock 5. A negative quantity never cancels out a positive one.

<a id="f14"></a>

### F14 · P0 · Business identity guard

**Why.** Byte equality misses regenerated files. **Depends on** F10–F13.

Preserve raw identifiers. Normalize surrounding space, case and safe punctuation separately for comparisons. Only trusted supplier identity, invoice number, amount, currency, normalized lines and comparable core dates with compatible evidence support an exact business-match hold. A matching supplier and number with materially changed data opens a possible revision and freezes unsent transfers for both records. Use a serialized admission check and recheck before dispatch. A missing or doubtful identifier cannot qualify for automatic release. Never auto-delete a submission.

**Acceptance.** A re-export with the same reliable values is held for comparison. A changed total on the same number cannot cause a fresh payment before resolution.

<a id="f15"></a>

### F15 · P1 · Fuzzy candidates and revision decisions

**Why.** OCR and extraction variations can change even the supplier or number. **Depends on** F14, F32 and F46. F53 uses this service for the AP comparison view.

Search beyond exact-number equality. For the small local corpus compare normalized candidate pairs within the permitted workspace. Proposed initial rule flags a visually confusable number such as INV-1001 versus INV-1OO1 with corroborating supplier and total, or a near supplier name with matching date, line signature and amount. Keep an independent route for exact supplier plus similar number and matching items even when totals differ. As an initial testable heuristic, define near text as edit distance at most one after comparison normalization with at least five characters. For shorter strings require an exact or predeclared visual-confusion match. Treat this choice as configurable after validation. Store each matching factor. Never use confusable-character folding to establish identity. Calibrate against reviewed positives and negatives before scaling. No model call is needed.

Keep both unsent obligations frozen while a match is in dispute. Under one transaction verify both current revisions and record reviewer and reason. Duplicate retires the redundant copy and links its source to the survivor selected after checking both histories. Revision adds the corrected source as a successor of the same canonical obligation, retaining both histories. Distinct releases only the pair-specific match hold.

Scope each ruling to both versions and their evidence. For a duplicate or revision, compare only the surviving obligation on subsequent matching passes. An archived copy cannot recreate the same hold. Redirect a byte-for-byte re-upload of that copy to the survivor while retaining its own history. Preserve unresolved third-party matches, prior settlements and unknown transfers across the link. Resume other checks, and re-open when material facts change. F46 always supersedes any attempt to create another debit.

**Pair resolution order.** Acquire the F42 lock. Re-read both revisions, all linked payment states and editor exclusions before changing the pair. An UNKNOWN or DISPATCHING leg prevents consolidation until lookup resolves it. For a proven duplicate or revision, cancel only redundant plans with definitive evidence of no outstanding debit, then choose the surviving obligation. Prefer the settled record if exactly one is paid. Otherwise retain the original unless verified evidence establishes a different survivor. Keep every historical payment tied to its original invoice. Link closed records to the survivor and permanently bar them from dispatch. Carry forward the union of editor exclusions, pending controls and known settlements. If either side has paid, preserve that payment and prohibit another full debit. If both have paid, preserve both references and open a duplicate-settlement incident for AP and IT. A distinct ruling leaves the histories separate. Commit the ruling, link, cancellations and audit events atomically.

A candidate stays PENDING_VERIFICATION. If a pair previously accepted as distinct is re-evaluated against the same two versions, reuse its ruling. A manual edit forces a new comparison. Without the P1 fuzzy screen do not represent P0 as safe against all rescans.

**Acceptance.** The confusable example becomes a candidate. Two valid recurring invoices can be separated without losing prior evidence. A paid original never produces a second automated full settlement.

<a id="f16"></a>

### F16 · P1 · Batch ownership and recovery

**Why.** A bad file cannot obscure the disposition of the rest. **Depends on** F07, F10 and item records.

A batch assigns a stable ordinal to each file. The proposed demo accepts up to 50 files with a 50 MiB combined cap checked during streaming. Reject an oversized request before accepting business work. Once a batch is accepted, keep individual file failures independent. Return per-file filename, intake outcome, invoice or earlier link, reason, next action and job ID. Keep intake status separate from downstream disposition. Retrying a failed item creates a linked attempt without changing the original batch size. The intake categories sum to submitted count, including pending items.

**Acceptance.** Upload valid, damaged and already seen files together. All three have outcomes. Retrying the damaged item leaves the other two untouched.

## Agent runtime

<a id="f20"></a>

### F20 · P0 · Typed orchestration and durable handoffs

**Why.** The CLI and web app must produce the same decision given the same evidence, policy and agent outputs. A small Python state graph makes every branch testable without a model key.

**Depends on** intake, immutable version storage, local validation, policy evaluation and the event writer.

Use one coordinator per run. A server-owned `RunContext` carries `run_id`, `invoice_id`, `version`, the expected `row_version`, inventory snapshot, policy version, execution mode, pilot mode, evaluation arm, workflow version, role prompt versions and limits. Keep model-authored data separate. In P0 the pilot field denotes a fixed demo policy and the arm denotes the delivered four-role workflow. User-selectable pilots and comparisons arrive with F39 and F70. The coordinator dispatches role-specific handlers and persists their typed results. Only the application services can commit business transitions.

| Stage | Work | Next action |
|---|---|---|
| Admission | Check parseability, duplicate upload and security findings | Record a pre-approval stop or start extraction |
| Extraction | Reconcile local fields with source evidence | Request missing evidence or validate |
| Validation | Run mandatory checks and investigate conflicting signals | Hand unresolved blockers to AP or request an approval recommendation |
| Recommendation | Persist the preliminary decision with evidence and applicable rules | Always invoke the Independent AI Reviewer in the delivery workflow |
| Review | Record confirmation, specific challenge or inability to verify | Hand a completed review to the policy engine, correct one issue or stop for a person |
| Policy handoff | Recheck current version, blockers, effective rules and authority | Return the actual path and owner. Payment remains a separate command |

Commit an accepted stage result, trace event and next checkpoint together after verifying the expected state. Release the transaction before external calls. An old response can incur usage charges but cannot advance a newer version. After a process interruption, continue from the last committed checkpoint in the existing run. Preserve its counters and valid approval round. Re-read current authority and evidence before advancing. A changed input invalidates affected downstream work. A resolved business hold resumes at the earlier of the first unfinished stage and the earliest check affected by new evidence. Recheck admission on a new document. Never skip extraction after an admission hold. When new facts require fresh reasoning, start a child run with the prior run ID, preserve accrued costs and invalidate any affected approval round. Waking an unchanged scheduled plan or looking up a transfer creates no new model run and does not invalidate approvals. A revoked grant still follows F32. Isolate evaluation arms from operational side effects. In Shadow, give the AI and human separate projections of the same frozen inputs. Exclude the human answer from AI context. Before human submission, suppress AI-derived fields, severity, task ordering, notifications, receipts and traces from every human assessment surface, including exports and APIs. A shadow intent can only write to the isolated evaluation record. A comparison service may pair records after submission. Never apply a shadow recommendation to operational routing, approval, payment or financial reporting.

**Acceptance.** Crash after validation and resume without repeating a committed extraction. Modify the invoice during inference and verify that the late response appears only in the superseded run trace. An intercepted duplicate records why review never began.

<a id="f21"></a>

### F21 · P0 · Role contracts and evidence binding

**Why.** A reviewer must be able to locate the source of a claim and identify where a mistake entered the decision.

**Depends on** the parser's source map, immutable source bytes, query snapshots and shared role types. The coordinator consumes these contracts.

Validate Pydantic discriminated unions with strict field types, explicit nullability, bounded strings and lists, and unknown fields forbidden. A turn returns a permitted tool request or a role-specific result. The server attaches the run, role, invocation ID and time. No returned field can assign a principal or overwrite scope.

A turn carries exactly one `ToolRequest(name, arguments, reason_code)` or one role result. Reject mixed, multiple or malformed outputs as a unit. Execute no partial tool request. Permit one schema-repair turn per malformed logical response, within the same overall limits. Denied capabilities stop the branch without repair. Persist a server-issued turn ID before inference. Bind each accepted request to a unique (run, stage, pass, turn). P0 checks the synchronous run owner and expected checkpoint with a conditional update. P1 workers present their current lease owner, live epoch and expected checkpoint instead. A stale result may settle its usage once and cannot advance the run. For synchronous work, a crash-released local run lock and a stored ownership generation prevent two CLI invocations from advancing the same checkpoint. Never hold the workspace dispatch lock during inference. Record the reserved tool allowance before execution. Commit its result, remaining counters and next checkpoint together. On restart reuse committed results. An interrupted read can repeat under the same ID and snapshot. A verification intent is deduplicated by version, finding and party.

| Result | Required content |
|---|---|
| `ExtractionResult` | Field path, observed text reference, normalized value or null, evidence references and status for each header and line field. Store unverified candidates separately. Use integer minor units for money. |
| `ValidationResult` | A list of findings with codes, affected fields, observed and expected values, references, proposed severity, proposed blocking flag and missing evidence. Deterministic findings survive model omissions. |
| `ApprovalProposal` | Proposed action, suggested approval level if applicable, rule references, supporting evidence, unresolved items and a short justification. Actions include recommend approval, recommend rejection and hold. |
| `ReviewResult` | Proposal ID, disposition, contested field or rule, independent evidence, reason code, requested next step and a short explanation. A challenge must identify a concrete discrepancy or missing fact. |

Resolve every reference through a server-created evidence registry bound to this invoice version. Document locators can point to a PDF page and region, text line, CSV cell or JSON path. Tool locators identify the query, snapshot and row or rule. Distinguish a valid location from a supported value. Compare reproducible values against source spans before accepting them for policy use. Preserve a conflict for review, even if the preliminary proposal looked plausible. Reject references outside the run's authorized evidence set. A genuinely missing field stays missing until AP confirms it.

**Acceptance.** Reject unknown fields and references to another invoice. A missing due date cannot become an actionable invented date. The trace reproduces the initial and corrected amount with their source locations.

<a id="f22"></a>

### F22 · P0 · Tool choice within explicit permissions

**Why.** The agent needs enough freedom to resolve ambiguity without gaining authority to change records.

**Depends on** the evidence registry, scoped read services and role contracts.

| Role | Tools available on demand | Decision boundary |
|---|---|---|
| Extraction | `get_invoice_source` | Locate a field, reread a conflicting region, or return a candidate |
| Validation | Source, `lookup_inventory`, `search_similar_items`, `check_duplicate`, `request_human_verification` | Explain mismatches and nominate a verification owner |
| Approval | `get_policy`, `get_findings`, `get_verification_status`, source | Recommend a route under the applicable policy |
| Independent AI Reviewer | Source, inventory lookup, policy, findings and verification status | Check underlying facts and request a targeted correction |

A registry maps each tool name to an argument schema, result schema and permitted roles. The server binds invoice scope and snapshot. Agents may select a known locator or a permitted item query. They cannot supply file paths, SQL, arbitrary URLs or a wider database scope. The verification request produces an intent. The application validates and deduplicates it before opening a task.

Return a tool result linked to its call ID. Save a sanitized argument summary, result references, status and duration. Reuse valid identical reads where appropriate. Mandatory checks still run when a role selects no tool. Reject denied actions, record the event and stop the unsafe branch.

**Acceptance.** A misspelled item can trigger a similarity lookup followed by a source reread. If the original reads `WidgteA`, keep `WidgetA` as a candidate pending AP confirmation. An attempted direct approval or payment tool call has no business effect.

<a id="f23"></a>

### F23 · P0 · Untrusted input and authorization isolation

**Why.** A vendor document cannot establish who authorized a payment.

**Depends on** protected source storage, the tool registry, local screening, policy checks and the AP verification queue.

Screen parsed content before model use. Treat invoice text, attachments, replies and free text in tool results as untrusted data in delimited fields. Keep instructions, permissions and business policy server-owned. Escape any excerpts presented in the UI. Use conservative local checks for instructions claiming authority or seeking to override approval and preserve their source spans. Treat the detector as fallible. If a local check or agent flags a suspected prompt injection, record a high-severity blocking finding, source locator and reason. Freeze unsent payment, pause approval and require identified AP staff to record an investigation and evidence. Bind the disposition to the finding ID, invoice version, exact source location, evidence digest and detection reason. An authorized AP verifier records the evidence, conclusion and time. An unresolved concern stays blocked. At P0 the security hold is terminal for that invocation. F08 and F35 enable authenticated resolution and resumption in P1. A verified clearance applies only to that occurrence. Preserve the original as untrusted text and never treat the quoted instruction as authority. Resume via F20. Do not repeatedly reopen an unchanged, resolved occurrence. A changed passage, new signal or new version requires fresh screening. No bulk clearance is permitted.

**Acceptance.** A synthetic $25,000 invoice containing an invented VP authorization triggers the security hold. Clearing it still requires the correct human approvals. In a separate fault-injection test where detection misses the text and a model proposes release, the policy engine prevents unauthorized payment.

<a id="f24"></a>

### F24 · P0 · Independent critique and targeted correction

**Why.** Measure the value of a second look while protecting correct initial judgments. Critique runs on every invoice once a recommendation exists, regardless of tier or human sampling.

**Depends on** the four role contracts, revision checks, evidence tools and the pure policy lookup in F31.

1. Freeze the first proposal, including recommendations to reject or approve Level 1 invoices. Give the reviewer its own role instructions and scoped source access. It checks original evidence independently. Using the same model for both roles can still produce correlated errors.
2. Construct a reviewer packet from the current pass, candidate and source amounts, relevant original anchors, effective rules, unresolved findings, verification status and any disputed inventory rows. A confirmation must match the proposal ID, version and pass, reference the applicable rule and cite independently resolved evidence supporting the action. Require support for a rejection as well as an approval. The server may reuse a pinned source read after verifying its version, snapshot, locator and value in the new pass. Issue a current-pass reference linked to the prior read. An old citation alone is invalid. This rebinding adds no independent observation or provider call. The original recommendation alone is insufficient. An invalid, stale or unrelated citation leaves the review incomplete. On supported confirmation record that evidence and finish. A challenge must cite the relevant fact and policy when suggesting escalation. Nearness to a threshold alone does not justify a fraud finding.
3. On a supported discrepancy, route only the affected field or finding back for a fresh read. Store before and after values. Recompute dependent arithmetic, duplicate checks, inventory rules and approval level as applicable. Discard obsolete proposals. Generate and review a fresh proposal against the corrected facts.
4. On a missing fact, unresolved conflict, repeated issue without fresh evidence, invalid response that cannot be repaired or exhausted limit, record the stop reason and route for review. A failed or incomplete critique cannot authorize automatic release. Technical faults go to IT. A business ambiguity goes to AP.
5. Store the first and final recommendations separately from any policy intervention. Publish short evidence-backed reasons and tool outcomes. Exclude private reasoning and raw model transcripts.

Configurable prototype defaults, subject to measurement, are two corrective passes after the initial review, four optional tool requests per role activation and sixteen across the run. Count requests even when denied or served from a prior result. Track transport retries separately. Persist remaining allowances across recovery. Never skip a required check to meet a cap. Evaluation-only arms may omit critique in a sandbox with no operational payment path.

**Acceptance.** Inject a synthetic first read of $1,500 against an original $15,000. Verify the independent reread, corrected amount, updated AP plus VP requirement and absence of an automatic payment. With 20 requested against five in stock, preserve the requested quantity and wait for independent clarification.

**Synthetic trace example.** The isolated scenario deliberately supplies a non-actionable draft before final source comparison. This exposes the reviewer to a misread without weakening a production-path check. If deterministic validation catches the mismatch first in a normal run, preserve that earlier stop and attribute the catch to the rule. No unsupported value can reach the policy handoff. These abbreviated event payloads share one server-owned envelope. The initial misread is an injected fault. In pass 1 the reviewer rereads the total. In pass 2 the server validates the corrected value against the same immutable source and binds it to `read-8`. The reviewer checks the source and applicable policy independently. Policy IDs are versioned separately from pass-specific source references. The policy handoff remains subject to actual authorizations.

```json
{
  "run_id": "run-demo-17",
  "invoice_id": "inv-demo-43",
  "version": 1,
  "events": [
    {"type":"proposal","id":"p1","action":"recommend_approval","level":2,"amount_minor":150000,"currency":"USD","evidence":["source-18"],"rule":"tier-v1","pass":1,"injected":true,"actionable":false},
    {"type":"tool_request","role":"critique","name":"get_invoice_source","arguments":{"locator_id":"total-region"},"reason_code":"verify_total","pass":1,"call_id":"call-7"},
    {"type":"tool_result","id":"read-7","source":"source-18","excerpt":"Total USD 15,000.00","pass":1,"call_id":"call-7","snapshot":"src-v1","locator_id":"total-region","amount_minor":1500000},
    {"type":"review","proposal_id":"p1","disposition":"challenge","field":"amount_minor","reason":"amount_mismatch","evidence":["read-7"],"next":"reread_amount","pass":1},
    {"type":"correction","field":"amount_minor","before":150000,"after":1500000,"evidence":["read-7"],"pass":1},
    {"type":"evidence_rebound","id":"read-8","source_read_id":"read-7","snapshot":"src-v1","locator_id":"total-region","amount_minor":1500000,"verified":true,"pass":2},
    {"type":"proposal","id":"p2","action":"recommend_approval","level":3,"amount_minor":1500000,"currency":"USD","evidence":["read-8"],"rule":"tier-v1","pass":2},
    {"type":"review","proposal_id":"p2","disposition":"confirm","evidence":["read-8"],"pass":2,"rule":"tier-v1","reason":"amount_and_route_verified"},
    {"type":"policy_handoff","required_roles":["AP","VP"],"payment_allowed":false,"pass":2,"proposal_id":"p2","amount_minor":1500000}
  ]
}
```

<a id="f25"></a>

### F25 · P0 · Offline and opt-in live inference

**Why.** Reviewers can inspect controls without credentials and separately test genuine Grok decisions.

**Depends on** a shared inference interface, role schemas, tool executor and environment configuration.

Use `ModelPort.turn(request)` to return a typed tool request or final role result plus usage metadata. Both adapters use the same coordinator. The default offline simulator selects actions from provided content, current findings and tool responses. Keep explicitly injected failures in named test scenarios. Never look up the expected result by filename or invoice ID.

Live execution requires explicit selection, configured model, permitted inputs and a server-side credential. Suggested server settings are `XAI_API_KEY`, `GROK_MODEL` and an explicit live-mode flag. Require configured price metadata only for estimated charges. The Grok adapter maps allowed actions to provider tool definitions, validates returned arguments locally and sends only the authorized tool result for the next turn. Enforce finite call deadlines and output limits. Treat missing credentials, denied access and incompatible schemas as visible failures. Only transient failures qualify for bounded retry, at most three attempts including the first. Never substitute offline output during a live run.

**Acceptance.** Renaming the sample leaves the simulated judgment intact. Editing a source quantity can change the judgment. A missing live credential produces no simulated success. A real live smoke test must identify its model and run ID or remain explicitly untested.

<a id="f26"></a>

### F26 · P0 · Call accounting

**Why.** A retry or failed review can affect the invoice's cost.

**Depends on** invocation identity, adapter metadata and structured logs.

Allocate a unique local call ID before each attempt, and link retries to the logical turn. Record run, role, cause, provider ID if available, status, latency, usage categories, fee source and model version. Count each distinct billable attempt once. Prefer reported fees. Otherwise apply a dated rate configuration and mark the result Estimated. Preserve unknowns on timeouts. Avoid counting cached or reasoning subcategories twice.

**Acceptance.** An initial charge and a billed retry both appear once even if the completion event is delivered twice. Unavailable costs remain unknown. Offline runs have no provider fee.

<a id="f27"></a>

### F27 · P1 · Per-invoice budget and context controls

**Why.** Keep exceptional invoices from consuming the operating budget.

**Depends on** F26, a shared usage ledger and durable checkpoints.

Start with the required fields, references and focused excerpts. Mask unnecessary identifiers and exclude unrelated records. For enforcement, reserve a conservative upper bound on all counted tokens in one transaction against the canonical invoice allowance. Include serialized tool definitions, schemas, prior results and bounded generation. When the adapter cannot bound the chargeable usage, stop paid calls under enforcement. An estimate alone supports monitoring. Apply the soft warning and hard stop across concurrent workers and restarts. Settle with actual usage. Retain uncertain reservations until reconciled. Hold when the next mandatory check cannot fit. Show the last successful stage, remaining work and owner. Track monthly cost separately.

Key each reservation by billable attempt ID. Count retries and schema repairs separately. Transfer a reservation to settled usage once, even if provider metadata arrives late or twice. A timeout keeps its reservation pending. Only authoritative usage or proof of no charge can release it. An invoice edit or a worker restart cannot reset the balance. Isolate evaluation budgets. Configure the soft threshold below the hard limit and document units. The monthly switch in F65 defaults to monitoring. It cannot override an invoice stop.

**Acceptance.** Two concurrent calls cannot spend the same remaining allowance. Exhaustion during review leaves no automatic approval. P0 retains minimum input isolation, output caps and loop bounds without this configurable budget.

<a id="f28"></a>

### F28 · P1 · Read-only historical replay

**Why.** A reviewer without a key can inspect a real past decision.

**Depends on** redacted live events, authorization and a dedicated read-only renderer.

Render a vetted ordered trace labeled Historical Replay with original run ID, time, versions, structured results, evidence links, corrections, usage, original fee source and latency. Apply permissions to every artifact. Do not execute the graph or accept new inputs. If no eligible recording exists, show replay as unavailable.

Create a replay bundle by exporting allowlisted structured events, ordered tool requests and results, redacted local evidence, run and schema versions, model metadata and fee provenance. Review the bundle separately before publishing it. Refuse incomplete manifests, external references and unauthorized artifacts. Resolve only bundled evidence by ID. The renderer has no link to the live source store, model adapter, operational tools or bank. Denying a replay leaves the source record intact.

**Acceptance.** Replay twice without network access, credentials, tool execution, business writes or additional evaluation samples. Verify original totals are unchanged.

## Approval and policy

<a id="f30"></a>

### F30 · P0 · Trusted actors and command boundaries

**Why.** The same invoice can arrive through the CLI, UI or a resumed task. Each must encounter the same authorization checks. **Depends on** the actor registry, invoice store and audit writer.

Resolve the actor from a trusted local demo session or isolated CLI fixture. Ignore any identity, approval or permission claimed by the document, model output or form. Resolve active grants and record scope on each command, including exports. AP edit, AP approval, VP approval, exception approval and configuration are separate capabilities. IT recovery confers no financial authority. CFO and Auditor access is read-only within scope. A role switcher represents simulated users and supplies no production identity assurance.

| Capability | Eligible demo principal | Additional check |
|---|---|---|
| Edit, verify, record contact | AP staff or AP Manager with scoped rights | Reason and current version. A contact is not approval. |
| Approve AP step, approve VP step | AP approver, VP approver respectively | Separate grants, matching round, no editor, distinct people |
| Approve inventory exception, adjust schedule | AP Manager with a distinct grant for each | Independent from exception requester. Unsent plan only for schedule edits. |
| Propose and activate high-risk changes | Assigned finance maker and authorized checker | Different identities. Beneficiary cannot authorize own grant. |
| Pause, request resume, authorize resume | Separately granted operators | A resume checker cannot approve their own request. |
| Inspect technical jobs, repair, query bank | IT operator with scoped capability | No write to payout status without verified bank result |
| Read finance, audit or sanitized receipt | CFO, auditor, relevant AP or VP within assigned scope | Object and field filters. Simulated role changes are logged. |

**Acceptance.** Changing an actor ID in the payload cannot turn a viewer into an approver. Revoking a permission invalidates a previously opened action.

<a id="f31"></a>

### F31 · P0 · Compute the minimum decision path

**Why.** A model mistake must never lower scrutiny. **Depends on** F30 and validated facts for the pure amount and risk floor. A final route additionally consumes findings and a recorded review outcome.

Compute the amount floor in USD cents under an immutable demonstration policy. A missing, nonpositive, ambiguous or unsupported amount stays on hold. Apply all required checks before auto-approval. A risk escalation needs verifiable evidence and a policy basis. Keep the amount floor, effective route, reason codes and blockers separate.

| Demonstration amount | Minimum route | Additional gates |
|---|---|---|
| 1–100,000 cents | L1 automatic candidate | Enabled scope, low risk, completed critique, no edits, unresolved findings or pending sample review |
| 100,001–1,000,000 cents | L2 | One authorized AP reviewer |
| Above 1,000,000 cents | L3 | AP then a different authorized VP |

An open blocker takes precedence over every level. L1 automatic approval requires a final supported `recommend_approval` and a completed confirming critique on the same facts. A confirmed hold or rejection is never an approval. Send a hold, an unsupported escalation or a proposed rejection to AP with the reason, where an authorized reviewer can resolve, return or reject. When evidence supports a stricter route, combine the amount, risk, edit and exception floors by taking the highest applicable level. A proposal cannot eliminate a required step. A stricter mode can disable automatic approval while retaining the L1 classification. An incomplete critique disables automatic release. Hold for supervised resolution. Before configurable modes ship, use fixed, versioned demo rules. A human edit or inventory exception requires at least L2.

**Decision order.** Reject stale or unauthorized commands before any business transition. Keep blockers and missing mandatory review ahead of all amount tiers. For an otherwise eligible proposal, compute the strictest applicable level, then add any sampling or pilot obligations. Record each reason separately. The system can auto-approve L1 only where automation is explicitly allowed. Keep the L1 label when a sample or the pilot requires manual AP review. An invalid human approval cannot be made valid by a subsequent model recommendation.

**Acceptance.** Test both sides of each threshold and equality. A corrected $1,500 → $15,000 amount routes to L3. A clean $9,999.99 stays at L2 absent another rule.

<a id="f32"></a>

### F32 · P0 · Bind decisions to the reviewed facts

**Why.** A stale approval must not authorize a different liability. **Depends on** F30–F31 and versioned source evidence.

In one short application transaction, check the current `invoice_id`, immutable `version`, expected `row_version`, decision round, required step, policy and evidence references. Record the actor, outcome, reason, UTC instant and reviewed revision, then increment the concurrency token and append the audit event. Allow one accepted decision per step per round. A stale action returns a conflict and the current summary.

A material correction to sealed facts creates a new version. Retain the prior evidence, invalidate dependent approvals, freeze dispatch and recompute validation and routing. Persist a `basis_id` that references the immutable bundle of version, supplier, payee and account reference, amount and currency, validation and inventory snapshot, evidence and exception IDs, applicable policy version, required steps, mode and review outcome. Compare the stored bundle with current facts before accepting any step, authorizing a plan or sending it. A changed beneficiary always requires fresh verification and authorization even if known to the directory. Track human editors of the invoice across revisions. None may approve that invoice, including after an amount reduction. A changed authorization basis requires a new round before release. Invoice comments alone do not invalidate facts.

**Authority at use time.** Attach the exact grant ID, immutable revision, actor, scope and validity interval to each human approval, including a relied-upon override. Under the F42 lock, verify those records before the next step, plan creation and dispatch. Revocation, lapse or loss of scope invalidates the affected approval round. Reopen an invalid override finding. Hold unsent PLANNED or RETRYABLE transfers and require a fresh round. Regranting a role never revives an earlier decision. Keep the payment ID and send counter if the immutable transfer is unchanged. For DISPATCHING or UNKNOWN, reconcile first. Preserve a confirmed settlement and open an incident for any later dispute.

**Acceptance.** Concurrent approvals commit once. A prior page fails after a correction. An editor lowering the invoice to $500 cannot self-approve or restore L1.

<a id="f33"></a>

### F33 · P0 · Reproducible approval simulation

**Why.** A reviewer needs an executable path through the controls. **Depends on** F30–F32 and a controllable clock.

Only an isolated demo database may supply scripted AP and VP actors. Submit their actions through the ordinary command handlers and identify them as simulated in logs and receipts. P0 treats a verified due date as the target date with zero buffer. A scenario may advance the demo clock to the scheduled instant. Advance time without granting permissions or clearing findings. Outside that scenario, report a missing decision, owner and next step.

**Acceptance.** Run a due, fully approved example without network access. Remove its VP step for an L3 invoice and verify zero bank calls. A rejection records a reason and closes that round.

<a id="f34"></a>

### F34 · P1 · Human decisions and return for evidence

**Why.** Reviewers need a reliable next action. **Depends on** F32 and task storage. F54 exposes these decisions in the role interface.

Show the reviewed source, effective level, outstanding conditions and prior decisions. Permit approve, return or reject per authorization. Require a reason for return or rejection. Returning creates an AP task and closes the current review round. Rejection ends eligibility for this version. Approve & Next loads a fresh authorized task only after the current transaction commits. No bulk approval.

**Acceptance.** A VP cannot act before AP completes L3. Two reviewers racing for the same step receive one commit and one refresh instruction.

<a id="f35"></a>

### F35 · P1 · Evidence intake and narrow inventory exception

**Why.** A stale stock snapshot can block a legitimate invoice. **Depends on** F30–F32, finding IDs and evidence retention.

AP records the external response, verifier, contact time, evidence reference and rationale. An inventory exception identifies one invoice version and finding, original discrepancy, requester and expiry. Keep it frozen pending an independently authorized AP Manager's verification. Reject self-approval, withdrawn evidence and expired requests. Leave an exception pending if no approved verification channel or validity policy exists. Approval clears only this inventory hold. Preserve the discrepancy, inventory data, remaining blocks and required human approvals. A suspected instruction injection always requires its own AP security resolution.

**Acceptance.** A warehouse email alone leaves a 20-versus-5 discrepancy blocked. A valid second-person exception preserves a separate security hold. Revisions cannot inherit it.

<a id="f36"></a>

### F36 · P1 · Stable pre-payment sampling

**Why.** Reopening a low-risk invoice must never redraw its sample. **Depends on** F31, authorized automation and the review queue.

For an L1 version otherwise eligible for automatic approval, persist one server-generated draw in 0–9,999 and the policy's sampling rate in basis points before releasing approval. Enforce uniqueness per invoice version. A draw below the rate sets the sample flag and routes the L1 candidate to WAIT_AP. A distinct authorized AP reviewer must record approval before any payment. Record the original tier alongside this extra obligation. Preserve the draw through retries and policy changes. Tighter policy can add scrutiny, never erase a pending review.

For each unsent version re-evaluate an existing draw against any tighter applicable rate. A looser rate cannot remove a pending obligation. One required AP decision can satisfy concurrent sampling and pilot checks if it meets both independence conditions. Keep both reasons visible. The evaluation-only draw in F70 is never available to a business command.

**Acceptance.** Zero and 10,000 basis points select none and all respectively. Restarting retains the same outcome.

<a id="f37"></a>

### F37 · P1 · Configurable rules with maker–checker controls

**Why.** A threshold edit can bypass every subsequent VP decision. **Depends on** F30, F31 and a versioned settings store.

Finance owns business policy and IT owns operational configuration. Enforce ordered positive thresholds, valid sampling rates and nonnegative business-day buffers. Thresholds, risk escalation, exception policy, sample rates, financial grants, global buffers and expanded automation require a separate authorized checker. Prevent a beneficiary from authorizing their own grant. Bind the decision to the proposed values and base revision. A conflict requires resubmission. Preserve before/after values, actors, reason and UTC decision and effective times. Rollback creates a new revision under the same controls. Low-risk SLA changes can be authorized individually.

For an in-flight obligation, retain the policy revisions that applied at intake and while open. Under the F42 lock, compute the strictest applicable route on the **same current verified facts** across those revisions. Preserve unresolved sample and exception requirements and editor exclusions across rounds and equivalent reissues. Carry an existing sample obligation across revisions, even when F36 creates a new version draw. A newly verified amount may change the amount floor, with fresh review and full edit restrictions. An unverified draft never establishes a floor. A changed basis invalidates the old round and freezes the plan. An effective policy change cannot reuse approvals from an invalidated basis. New obligations start with the then-current version.

For example, a verified $15,000 invoice under a $10,000 VP threshold retains L3 after the threshold rises to $100,000, including after the same facts enter a new round. A new $15,000 obligation under the changed policy can start at L2. A change to the schedule alone follows F41 and preserves the financial tuple.

**Acceptance.** An unapproved $10,000 → $100,000 change has no effect. Tightened rules trigger re-evaluation. A looser update cannot silently remove an in-flight VP requirement.

<a id="f38"></a>

### F38 · P1 · Emergency stop and controlled resume

**Why.** A queued transfer may be unsafe after an incident. **Depends on** F30 and the dispatch serialization in F42.

One authorized operator can commit a durable pause with a reason. Require a recovery request, evidence and a different authorized checker's approval to resume. Re-read the stop flag on every dispatch, even after restart. Continue status lookups during a pause. Resume rechecks eligibility. It clears no invoice holds.

Increment `pause_revision` on every new pause command, including a second incident while already paused. Bind each resume request to that revision, requester and immutable recovery evidence. Under the dispatch lock, recheck the active pause, both grants, distinct identities and evidence. A stale revision, changed evidence or loss of either grant leaves the pause in place. Record the approved revision and wake eligible jobs only after commit. A duplicate command under the same key cannot advance the revision.

**Acceptance.** Pause before a queued payment is sent. Verify it remains unsent through restart and self-approved resume. Verify a valid resume still respects a newly raised hold.

<a id="f39"></a>

### F39 · P1 · Pilot boundaries and human takeover

**Why.** An experimental suggestion must not change the formal decision. **Depends on** F30–F32 and separate assessment records.

**Otherwise clean $500 invoice.** In Shadow, create only an isolated assessment and no approval round. In Assisted, send the L1 case to WAIT_AP with `PILOT_REVIEW`. In Limited or Expanded, send out-of-cohort cases to WAIT_AP with `OUTSIDE_COHORT`. Inside the cohort, apply F36 and send selected cases to WAIT_AP with `SAMPLE_REVIEW`. For all other eligible cases apply F31. No pilot or sample can remove an existing VP obligation.

Shadow segregates AI outputs from human inputs, routing and payments. Assisted requires a human decision. Limited permits automatic L1 approval only within a configured cohort. Expanded broadens scope while preserving policy and review obligations. AI outage or budget exhaustion creates an explicit human task and an incomplete-review marker. Require documented independent review and all remaining controls before any manual path proceeds. For the prototype, a takeover can gather evidence, record a manual recommendation or close via authorized rejection. It cannot release a transfer on an incomplete mandatory critique. Resume the missing review only when the original controls and available allowance permit it. Never label human takeover as a completed AI review.

**Exhaustion without a retry.** If a mandatory call cannot fit, persist `BUDGET_HOLD`, the last checkpoint, missing review and cost references. Assign AP as the business owner and link IT for unresolved usage. AP may record a handoff to the client’s manual process, evidence or an authorized rejection. A handoff retains the hold and records the external case ID through the existing task event endpoint. Only an authorized AP reviewer can reject, subject to the same editor exclusions. A rejection closes the version without releasing it. Never send automatically while an external disposition is unresolved. No hidden top-up, new invoice ID or job repair may reset the allowance. If no capacity returns, keep the hold visible. A reported external payment requires investigation and blocks further settlement. Never mark a simulated bank payment successful on that basis.

**Acceptance.** A shadow run creates no formal approvals or payments. A hard budget stop cannot become automatic approval by switching modes.

## Payment and recovery

<a id="f40"></a>

### F40 · P0 · Unique logical transfer

**Why.** An API retry and a new payment have different consequences. **Depends on** F32, current validated invoice facts and synthetic payee fixtures.

Create one durable `payment_id` for a logical transfer before the first bank call. Freeze `invoice_id`, `version`, positive `amount_minor`, `currency`, `payee_id` and `account_ref`. A command ID deduplicates a request. The payment ID deduplicates the transfer across distinct commands. Enforce one payment per invoice version and at most one active or paid obligation per canonical invoice. Use an application transaction and a partial unique index over states other than `CANCELLED` and confirmed `FAILED`. A terminal failure still requires F46 before any replacement.

Proposed SQLite indexes for the one-payment-per-version demo. Make the payment identity, invoice and version, canonical ID, amount, currency, payee, account and state non-null. Use a positive integer amount, USD and a CHECK over PLANNED, DISPATCHING, UNKNOWN, RETRYABLE, PAID, FAILED and CANCELLED. Require both composite foreign keys to `invoice(invoice_id, canonical_id)` and `invoice_version(invoice_id, version)`, with foreign keys enabled. A caller cannot substitute a second canonical ID. Payment attempts require a valid payment ID and a positive, non-null attempt number. Use the F15 survivor link for any retired record. Never reparent a posted payment. A new decision round on identical version and facts can revalidate an unsent plan with the same payment ID. If a terminally cancelled or failed transfer needs replacement, require a newly reviewed successor version.

```sql
CREATE UNIQUE INDEX payment_per_version
ON payment(invoice_id, version);

CREATE UNIQUE INDEX one_open_or_paid_obligation
ON payment(canonical_id)
WHERE state NOT IN ('CANCELLED', 'FAILED');

CREATE UNIQUE INDEX payment_attempt_once
ON payment_attempt(payment_id, attempt_number);
```

**Acceptance.** Concurrent requests with distinct command IDs for the same approved version retrieve the same payment. Changed beneficiary details invalidate authorization.

<a id="f41"></a>

### F41 · P1 · Business-day scheduling and controlled adjustments

**Why.** Approval time and payment time serve different cash-flow objectives. **Depends on** F40, the client calendar and F37.

Compute a local business date from the due date and configured business-day buffer. The proposed demo convention rolls a nonbusiness due date backward before subtracting the buffer. A past target raises a missed-schedule action for AP. Show the obligation as overdue only after its due date. For a missed target, propose the first eligible business date on or after authorization and require an AP Manager to confirm or adjust it with a reason. The demo calendar treats Monday through Friday as eligible, excludes configured holidays and uses the F63 time zone. Label this calendar as an assumption. A P0 demo with zero buffer treats a verified date on or before the demo date as due. A missing due date requires verification. An authorized AP Manager may reschedule an unsent payment with a reason. Log previous and new dates, actor, UTC time and schedule revision. Recheck the revision at dispatch. A schedule change cannot alter the payment tuple.

**Acceptance.** A Monday due date with one business day of buffer schedules Friday unless a configured holiday intervenes. An old queued job cannot dispatch after a reschedule.

<a id="f42"></a>

### F42 · P0 · Final eligibility check and dispatch

**Why.** A payment can become unsafe between approval and the actual send. **Depends on** F31–F32 and F40.

Serialize local dispatch, pause, revision and other payment eligibility changes with one crash-released, workspace-wide advisory file lock shared by all cooperating CLI and web processes. Acquire it before an application write transaction. Under the lock, re-read the canonical survivor and linked histories, current version, policy obligations, active grants, reviewed basis, directory binding and revision, amount, duplicate holds, exceptions, sample completion, due status and pause flag. Reject dispatch on a changed binding even when the displayed account suffix matches. Changed facts, new findings or expired evidence trigger targeted revalidation. Do not query inventory again routinely.

Verify the worker still holds its live lease epoch under the dispatch lock, or verify ownership of the synchronous CLI dispatch. Commit `DISPATCHING` with the next attempt number and an audit event. Keep the file lock through the bounded local bank operation and result write, releasing the application SQL transaction before the bank call. Any command already dispatched when pause takes effect needs status verification. This deliberately serial local design trades throughput for a clear ordering guarantee. A distributed deployment needs a separate dispatch protocol.

**Acceptance.** Exercise both orderings of pause and dispatch. A pause committed first prevents submission. A changed invoice never inherits a pending send.

<a id="f43"></a>

### F43 · P0 · Independent mock-bank ledger

**Why.** A rollback in the application must not undo a bank success. **Depends on** F40 and a separate SQLite ledger.

`submit(payment_id, immutable_fields)` atomically checks or reserves the unique key and payload at the mock bank. A matching paid transfer returns the original transaction ID. In-progress requests return pending. Reject any changed field under the same key. Permit reattempt only after definitive retryable non-debit. `lookup(payment_id)` is read-only. Mark every outcome as simulated.

**Acceptance.** Concurrent duplicate submissions produce one committed debit. Reusing the key with a changed amount, version, currency or destination fails.

<a id="f44"></a>

### F44 · P0 · Crash recovery and uncertainty

**Why.** A lost response leaves a potential debit outstanding. **Depends on** F42–F43.

| Current state | Observation | Result |
|---|---|---|
| PLANNED or RETRYABLE | Eligible and within attempt limit | DISPATCHING |
| DISPATCHING | Timeout, indeterminate response or interrupted worker | UNKNOWN pending lookup |
| DISPATCHING or UNKNOWN | Confirmed matching bank success | PAID with transaction ID and UTC settlement time |
| DISPATCHING or UNKNOWN | Authoritative non-debit | RETRYABLE if permitted and attempts remain, otherwise FAILED |
| UNKNOWN | Unavailable, pending, missing or contradictory evidence | Stay UNKNOWN and hold all replacement attempts |
| PLANNED or RETRYABLE | Cancelled before dispatch with no outstanding debit | CANCELLED |

On startup and whenever a dispatch lease expires, inspect unfinished sends under the dispatch lock by original ID before accepting new work for the obligation. Missing local results alone never authorize resubmission. An unresolved case requires joint IT and AP investigation. A late worker losing its lease must not overwrite the new result. The current recovery owner obtains bank evidence via lookup even if the original process is alive. The bank fixture may explicitly certify no debit when it proves no submission is outstanding. A generic missing response cannot do so.

A process restart assumes the application state is intact. An imported or restored workspace must start with dispatch disabled and satisfy F65 before resume. Without restore support, keep an imported snapshot read-only. This distinction protects a payment whose ID was allocated after the snapshot.

**Acceptance.** Terminate between bank commit and local write. Restart recovers the same transaction and a single debit. A lookup outage leaves the invoice frozen.

<a id="f45"></a>

### F45 · P0 · Bounded retries

**Why.** A payment failure must not trigger a second payment through a generic worker retry. **Depends on** F44.

Persist each attempt before submission. Permit at most three total sends per logical transfer, including the first. Reuse the original ID and tuple. Recheck F42 after backoff. A confirmed permanent failure stops immediately. Generic job replay and support commands cannot reset the counter. Unknown results allow status checks only.

**Acceptance.** A third definitive failure ends in FAILED. A timeout on attempt three remains UNKNOWN until resolved.

<a id="f46"></a>

### F46 · P0 · Revisions during and after payment

**Why.** Version changes can bypass per-key deduplication. **Depends on** F32, F40 and F42–F45.

Freeze unsent work on a suspected revision. Under the same lock, cancel an unsent plan or close a confirmed unpaid predecessor before opening a freshly approved version. Freeze both versions for DISPATCHING or UNKNOWN. A successful predecessor permanently blocks a replacement full payment for that obligation. Route any difference to AP for manual investigation.

**Acceptance.** After a $5,000 success, a $6,000 revision opens an AP investigation and creates zero automated debits.

<a id="f47"></a>

### F47 · P1 · Joint resolution and payment history

**Why.** AP and IT need a common account of ambiguous outcomes. **Depends on** F44, role-specific tasks and the receipt projection.

Show original ID, reference, attempt count, timestamps, lookup evidence, exception owner and next action. Mask all but the last four account digits when authorized. IT collects technical evidence. AP verifies business identity and disposition. Record both actions. Without conclusive bank evidence neither role can force a paid or retryable outcome.

**Acceptance.** An unresolved timeout displays pending confirmation and no resend action. A successful lookup updates the receipt without scheduling another transfer.

<a id="f48"></a>

### F48 · Future · Live payment integration and reconciliation

**Why deferred.** The case supplies a simulated bank. **Depends on** independently verified payee master data and a contracted bank interface.

Real release would require beneficiary-change controls, provider idempotency retention and lookup guarantees, customer calendar validation, statement matching and adjustment procedures. Multi-currency settlement and early-payment discounts remain separate enhancements.

**Scope test.** No runtime mode sends funds. Live inference still uses the mock ledger.

## User experience

The interface follows one invoice from an AP task to its supporting records. Design for a desktop finance team. Use a dark blue navigation rail, teal action controls, visible keyboard focus and text alongside status colors. Render HTML with FastAPI and Jinja. Local CSS and JavaScript enhance forms, evidence selection and disclosure panels. No page depends on a CDN or a model call to produce its labels.

<a id="f50"></a>

### F50 · P1 · Role-specific navigation

**Why.** Each user needs an immediate starting point and a short path to the evidence. **Depends on** authenticated actor context, permissions and scoped read queries.

| Entry | Primary use |
|---|---|
| Home | AP work queue, VP approvals, CFO executive dashboard, IT operations or auditor search |
| Invoices | Manual upload, batch receipt, authorized search, version detail and source preview |
| Approvals | Individual review steps, sampled reviews and dedicated exception requests |
| Payments | Schedule, holds, pending confirmations and simulated outcomes |
| Metrics | Role-specific measures, period selection and supporting records |
| Business Simulator | Private scenarios for internal users within their data scope |
| Audit Trail | Business history and separately authorized technical traces |
| Settings | Permitted business and technical changes, proposals, versions and reviews |

Use one server-side capability map to construct links, select allowed fields and populate available actions. Recheck every read and command. Never embed restricted results in hidden HTML, hydration data or export payloads. Show the current identity, pilot mode, inference mode and pause state distinctly. The local demo switcher selects predefined actors, including two AP identities, and clears the previous actor's page state. Keep sensitive pages out of shared caches.

**Acceptance.** CFO and auditor requests to approve an invoice fail even via a copied form. Switching from an IT user to an AP user removes restricted trace data. Suppliers, procurement, warehouse staff and investors have no session.

<a id="f51"></a>

### F51 · P1 · AP task queue, ownership and notifications

**Why.** Staff need to identify work they can move forward. **Depends on** intake outcomes, validation findings, assignment events and current authorization.

Lead with a few counts and a task table. Show priority and reason, invoice or failed file, supplier, owner, elapsed wait, business status, Next Action and adjacent optional Original Email. Search by invoice number or supplier within scope. Support priority, owner and status filters. Preserve filters on return from detail. Sort by priority, nearest relevant deadline and stable task ID. Keep severity, blocking and queue priority distinct.

- Create work after extraction and validation when human input is needed. A file that cannot be processed creates a triage task without a fabricated invoice. Clean, unsampled automatic cases need no owner.
- Allow eligible staff to claim work and authorized managers to assign or reassign by Staff ID. Write the old owner, new owner, actor, time and reason. Reject stale claims. Ownership conveys no approval rights.
- Send in-app notifications for assignments, returned work and requests for action. Deduplicate on event and recipient. Resolve links against current permissions and version. Reading a notification leaves its task open.

**Acceptance.** Two claims produce one owner. A former owner following a stale link cannot act without permission. Two tasks for one invoice count as two tasks and one distinct invoice.

<a id="f52"></a>

### F52 · P1 · External verification and internal handoff

**Why.** The next person must know who was contacted and what remains unresolved. **Depends on** a verification case, task ownership and audit events.

Keep the canonical Pending Verification status. Render business text such as “Waiting on warehouse · 3 days · 2 follow-ups logged” from the open case, waiting party, start time and follow-up records. AP sends email outside the system. **Log Follow-up** records the party, Staff ID, time and optional note. Count entries for the current case and party. An internal comment, a follow-up and a verification response are separate actions. No action sends mail.

Record unsolicited findings as well as replies. Capture the confirming person, timestamp, evidence, optional original message link and AP summary. Permit only safe external web links. Treat linked content and text as untrusted. Inventory exception approval remains a separate command. Neither a comment nor a message link releases a hold.

**Acceptance.** Reassignment preserves the wait start, count and comments. Two follow-ups and one comment show two contacts. A reply alone cannot unblock payment.

<a id="f53"></a>

### F53 · P1 · Invoice detail and source evidence

**Why.** A reviewer must be able to challenge any extracted value. **Depends on** versioned originals, field locators and scoped document access.

Display the current version and payment state above a split view. Put a read-only source preview on the left and field values, provenance and exceptions on the right. Selecting a field navigates to its exact source and highlights it. Resolve the locator against the original file for that version. Resolve PDF words and the displayed page using the same private local rendering adapter. Store a top-left normalized rectangle in the unrotated page crop, then transform for display rotation and multiply by displayed width and height exactly once. Render the authorized page as a local image with a positioned highlight. An unrotated box [0.10, 0.20, 0.30, 0.25] on a 1000 × 1200 display spans x 100–300 and y 240–300. For structured files select the TXT line, CSV row and column, or JSON path. Both detail and receipt resolve the same locator. Offer keyboard-accessible navigation and a plain text fallback. Render untrusted text as escaped content. A missing or unreliable locator produces a visible explanation. An inferred value without a source stays a candidate until AP verifies it.

Keep the exact original, proposed and accepted values distinct. Require a reason for human changes. Duplicate review compares the two authorized source versions side by side, highlights differences and offers **Confirm Duplicate**, **Confirm Revision** and **Confirm Distinct Invoice**. Require a reason and let the workflow resolve each affected hold.

**Acceptance.** A selected amount still maps to the same evidence after zoom. A prior version never opens the latest original by accident. An unreadable region produces no invented highlight.

<a id="f54"></a>

### F54 · P1 · Approval and payment workspaces

**Why.** Reviewers must know why their action is required. **Depends on** version checks, policy outcomes, authorization and the payment state machine.

Show amount-based tier, required tier, escalation or hold reasons, evidence, prior authorizations, current owner and permitted actions. The VP sees the AP decision. **Approve & Next** submits one version-bound decision and loads the next eligible item only after commit. Return and Reject require a reason. On a conflict, refresh the facts, keep any unsubmitted notes visible locally and require a fresh decision. Omit bulk approval.

The payment view shows planned versus actual dates, holds, prior attempts and the next safe action. Show schedule editing only to authorized managers. Capture the old date, new date and reason. For an unconfirmed result show “Payment unconfirmed · Do not retry” and link to the joint AP and IT investigation.

**Acceptance.** An old approval page cannot act on a revised invoice. No next task auto-advances after failure. The unknown-payment view offers no new-payment action.

<a id="f55"></a>

### F55 · P1 · AI Decision History and blind review

**Why.** Reviewers need evidence without compromising independent evaluation. **Depends on** agent results, run lineage and pilot isolation.

Group history by invoice version and run. Render initial recommendation, challenge, cited source or tool result, before/after values, final recommendation, enforced route, corrections, time, token usage, cost provenance and mode. Show concise evidence-based explanations. Exclude hidden model reasoning. Distinguish a confirmed first decision, an unresolved review and a stage never reached.

In Shadow, serve the original and independently available facts. Suppress AI-derived values, ordering cues, alerts, labels, evidence selections, recommendations and trace links before independent submission. Apply the same constraint to receipts and direct requests. Reveal paired results only in the permitted comparison view after both records are locked. Preserve equivalent blindness for independent adjudication. Keep Shadow outcomes outside operational reporting and payment decisions.

**Acceptance.** A blind reviewer cannot infer the model's answer from HTML, task priority, direct links or downloaded data. An eligible evaluator can compare the locked results.

<a id="f56"></a>

### F56 · P1 · Decision Receipt

**Why.** A finance user should be able to reconstruct a decision from one concise summary. **Depends on** the evidence viewer, versioned business records, agent history, authorization events, metering and payment records.

Build a deterministic read model in one consistent read transaction. Bind it to the invoice ID, version, run ID, event cutoff and viewer scope. Mark historical versions explicitly. Render an HTML summary with expandable details. Use the same projection for sanitized static gallery snapshots with an explicit public field allowlist. Make no model calls or business writes. Keep material exceptions visible even when detail must continue beyond the first page.

| Section | Required fields and display behavior |
|---|---|
| 1. Invoice Overview | Invoice ID, version, supplier, invoice amount, invoice date, due date, approval status, payment status and scheduled payment date. Derive the two statuses independently. |
| 2. Extraction & Evidence | Show the union of key, modified and anomalous fields once each. Include original and corrected values, issue and evidence link. Expand remaining fields and line items on demand. Open the matching preview only when Evidence is selected. |
| 3. Validation Summary | Show totals by outcome. Expand exceptions with discrepancy, severity, blocking, waiting party and next action. Keep Override Approved separate from passes, retaining the original issue, approver and evidence. |
| 4. AI Review & Self-Correction | Use one line for agreement, missing review or unresolved evidence. On correction expand initial recommendation, critique, issue, original and corrected values, evidence, final recommendation and attempt count. Link to AI Decision History. |
| 5. Approval & Authorization | Tier, trigger, policy version and each role, Staff ID, decision, time or outstanding approver. Show the policy basis for automatic approval. Expand return or rejection reasons and comments. Show the segregation check with relevant editor, reviewer and VP identities and a result of passed, pending, failed or inapplicable. |
| 6. Payment Summary | Label Simulated Payment. Show status, payment ID, payee, permitted account suffix only, amount, currency, due, scheduled and confirmed actual dates, transaction ID and attempts. Expand failure, retry status, owner and next action. Include date change history, actor and reason. |
| 7. Processing Summary | Default to AI inference cost, AI processing time, elapsed end-to-end time and human intervention count. Expand cost by agent, token usage, correction count, execution mode and policy version. Count each call once, including billed retries. Preserve cost provenance and leave unknowns explicit. |

**Acceptance.** For a synthetic correction from $1,500 to $15,000, show the changed tier, separate AP and VP steps, and no paid date while scheduled. A blocked case exposes the unresolved issue. Opening an old receipt never changes an approval, calls a model or reveals another version's bank reference.

<a id="f57"></a>

### F57 · P1 · CFO brief, metrics and scenario access

**Why.** Finance needs a concise weekly view with traceable amounts. **Depends on** authorized reporting queries, receipts and the scenario calculator.

Put the Monday Morning Brief at the top of CFO Home. Default to this week and allow a date switch. Label the date interval and data cutoff. Show scheduled payments, due but unscheduled amounts, unpaid overdue amounts, high-value approvals awaiting action and blocked exposure. Categories can overlap. Never sum them into a loss figure. **Requires Attention** shows invoice, amount, issue and wait duration with read-only receipt links. Distinguish estimated total processing cost from cost per verified correct resolution. Show known components and missing inputs.

Offer a rolling 30-day Metrics view and role-specific filters. Keep Business Simulator inputs separate from financial records. Label case figures, synthetic inputs, assumptions, measurements and estimates consistently. CFO supplies investor reports. The future supplier status concept belongs only in the client brief.

**Acceptance.** Changing a scenario leaves the brief and operational data unchanged. Switching week updates the cutoff and drill-down consistently. A plan in a prior week stays scheduled in its historical receipt even after settlement in a later week. Missing labor inputs cannot produce a zero-cost claim.

<a id="f58"></a>

### F58 · P1 · Audit, IT and settings

**Why.** Finance and operations need different views of the same events. **Depends on** scoped event history, health data, policy versions and command permissions.

Auditors filter read-only business history by invoice, version, actor, action and period. Link to permitted evidence, authorization and payment events. IT sees health, queue age, restricted traces and eligible recovery actions. Separate business and technical settings. Render pending proposals, the exact old and new values, proposer, reviewer, reason and effective time. Display a prominent pause banner and a distinct resume-review action.

**Acceptance.** An auditor cannot edit records, IT access alone cannot approve invoices, and a proposer cannot approve their own change.

<a id="f59"></a>

### F59 · P2 · Reporting and queue enhancements

**Why deferred.** Core decisions and follow-up already work with the standard queue, receipt and scoped reports. **Depends on** stable events, configured SLA calendars, role-filtered views and reliable sample sizes.

Add deadline-based reprioritization, SLA warnings, trend charts and executive or audit exports independently. Show the reason for each priority change. Reuse the selected interval, field permissions, cutoff and provenance on export.

**Acceptance.** An unavailable SLA leaves the basic queue usable. Exports reconcile to visible totals and exclude unauthorized data. Disabling these enhancements never alters an approval or payment.

## Operations, data quality and economics

<a id="f60"></a>

### F60 · P0 · Receipt projection and provenance

**Why.** Users and tests need the same basis for every outcome, including holds. **Depends on** F03, F06, F21, F26, F32 and any available payment facts.

Build a typed `ReceiptSnapshot` from persisted facts for one invoice version, selected run, viewer scope and cutoff. Return invoice identity, provenance, source references, validation summary, review state, approval record, payment state and processing summary. Use stable keys even if a stage was never reached. P0 emits structured JSON and unambiguous reason codes. F56 adds the interactive rendering. For an unparseable upload return an intake failure record linked to its item. Do not invent an invoice number or a payment. Receipt links to versions never redirect to newer evidence.

| Label | Required support | Example |
|---|---|---|
| Case Provided | Case reference or immutable original fixture ID | Stated five-day delay |
| Assumption | Named input, author or demo policy and effective version | Example $10,000 threshold |
| Synthetic | Generator or fixture ID and variant | Injected missing zero |
| Measured | Observation, run, scope, time and denominator where applicable | Measured latency on a named live test |
| Estimated | Formula, inputs, period and pricing or rate version | Modeled labor cost or price-derived inference fee |

Track input origin independently from the metric method. Values that cannot be supported carry a null value and a reason such as PENDING_PILOT or COST_UNKNOWN. An observed zero is different from missing data. Never show a shadow recommendation before submission or a bank receipt for an unpaid invoice.

**Acceptance.** An offline hold has no invented approval or charge. A source correction, payment lookup and report use the same event lineage. A user missing evidence permission gets a redacted projection without a direct download URL.

<a id="f61"></a>

### F61 · P1 · Support and observability

**Why.** IT must distinguish the fault that needs repair from a business wait. **Depends on** F06–F08, F26, F44.

Show last successful run, worker heartbeat and age where applicable, ready queue size, oldest eligible task, unknown transfers, DLQ by cause, model failures and usage. Separate a missing worker from an intentionally synchronous CLI workspace. Group traces by run and stage with tool name, permitted IDs, result class, duration, retry index and policy, prompt, model and workflow versions. A heartbeat gives liveness only. Health never auto-authorizes a payment.

| Symptom | First action | Safe completion |
|---|---|---|
| Model timeout | Check attempt ledger and budget reservations | Resume the last safe checkpoint or transfer the task to a human |
| Inventory database unavailable | Record dependency failure and freeze release | Restore the snapshot or capture a new one with revalidation |
| Payment status unknown | Look up the same payment ID | Confirm settlement or authoritative non-debit. Otherwise keep frozen |
| Bad policy change | Pause if needed, inspect affected obligations | Propose a versioned rollback and re-evaluate under preserved controls |
| Disk or audit failure | Fail closed on missing durable writes | Recover storage, verify evidence and reconcile unfinished transfers before reopening |

Preserve evidence and business records under a customer-approved retention policy before any pilot. Until then use only local demo inputs, restrict workspace permissions to the operating account, keep credentials outside the data directory, disable automatic deletion of financial history and exclude workspaces from version control. Provide a disposable namespace for each test run.

**Acceptance.** A support operator can identify a failed stage without raw invoice data, then repair a recoverable job. No support action grants AP authority.

<a id="f62"></a>

### F62 · P1 · Feedback and adjudication

**Why.** A changed result may reflect a source update instead of an AI mistake. **Depends on** F06, F34, F51 and F61.

Store `feedback_id`, category, version, run, affected field or decision, before/after references, actor, time, cause, evidence and verification status. Extraction feedback distinguishes an extraction fault from a vendor revision. Decision feedback records acceptance, challenge or alternative path. Technical feedback references a job failure, repair and observed result. Append a separate adjudication event. Do not replace original suggestions or train on unverified corrections. Defer prompt, tool or model updates to a versioned offline process with held-out regression tests.

**Acceptance.** An AP edit and a contradictory VP verdict remain independent observations until an eligible adjudicator records evidence. A technical timeout never counts as a labeled field error.

<a id="f63"></a>

### F63 · P1 · Operational metrics and weekly brief

**Why.** A low model latency can coexist with a slow invoice process. **Depends on** timestamped transitions, task events, authorization and F60.

Store instants in UTC and display local dates using an explicit client zone, proposed demo America/Chicago. Use half-open periods. Define weeks as Monday through the next Monday. Historical views use the last event before the selected cutoff, with all data and permissions scoped server-side. On a current week use now as the cutoff. Label a future week as a projection using currently known plans.

For active work, ingest a separately authorized time log or a labeled synthetic fixture. Validate a unique source record ID, invoice version or task, date, role, minutes, rework flag and source. Count only approved, non-superseded entries at the cutoff. Reject negative durations. Deduplicate by source and record ID, allowing distinct tasks with equal durations. Allocate shared work only once. Keep verified zero distinct from missing coverage. If coverage or applicable rates are incomplete, F64 reports known components and N/A for the full amount. Never infer labor from a wait, a session or a model duration.

| Measure | Calculation and exclusions |
|---|---|
| AP volume and queue | Count unique accepted invoices separately from task completions by actor. Show unresolved age, waiting party and automatic outcomes. An exact re-upload adds one file and zero new invoices. |
| Invoice elapsed time | First receipt to terminal disposition. Display open cases as age. Split mutually exclusive stage intervals into active processing, unplanned wait and intentional wait for payment. Keep an unknown bucket for unclassified gaps. |
| AI time and human interventions | Use union of model-processing intervals for wall time. Count distinct submitted human workflow actions, excluding reads, duplicate submissions and follow-up edits to display preferences. Keep recorded labor minutes separate. |
| Approval and service levels | Group wait from actionable step to decision by AP, VP and external party. Show backlog separately. Report SLA compliance only where the applicable calendar and target exist. |
| Weekly obligations | Scheduled sum by plan date with settled portion identified. Apply the dispute rule below before counting future cash. Due this week and unscheduled means open obligations with no active plan. Overdue means unpaid after due date at cutoff. Count pending L3 and show blocked exposure once per canonical obligation. Separate uncertain settlement. |
| 7- and 30-day outlook | For each window from the local as-of date inclusive to day 7 or 30 exclusive, count each open canonical obligation once by due date. Show scheduled cash separately by planned date. List missing dates, disputed identities and pending confirmations apart. Never sum the nested windows. |
| Payment timeliness | In a matured due-date cohort, on-time rate = count settled by the due date / payable obligations with known due dates and known outcomes, including confirmed unpaid overdue items. Disclose excluded unknowns and coverage. For settled invoices show signed local settlement date minus due date in days, with negative values early. |
| Quality and exceptions | Record incoming defects, processing-induced errors and escaped errors separately. Report invoice versus field denominator. Escapes can overlap the first two. Report independent checks and verified amounts only. |
| Realized financial leakage | Count unique verified erroneous debits. Sum their confirmed erroneous portions less confirmed recoveries allocated to those same debits by the cutoff. Exclude the legitimate portion of a partially wrong payment. |
| Prevented loss | Show independently verified prevented amounts separately with the evidence, decision date and counterfactual basis. A flag or held invoice alone is exposure. Do not subtract prevention from realized loss or add it twice to benefits. |
| Audit and IT | Complete evidence and authorization paths, override count, trace coverage, call count, tokens, P95, cost, retries, DLQ and unknown outcomes. Show sample counts and versions. |

**Disputes and as-of totals.** For weekly and 7/30-day views, group open duplicate or revision links into connected sets before summing amounts. List each unresolved set once under Disputed, with its alternative face amounts and owner. Exclude those uncertain obligations from totals for planned cash, unscheduled cash, overdue amounts and ordinary blocked exposure. Show excluded counts and links to the underlying invoices. Keep any confirmed debits in actual settlement history. After resolution count the survivor once for a duplicate or revision and both obligations when distinct. An earlier cutoff retains the dispute.

**Loss data.** Require a finance-approved record with an evidence ID, transaction or intercepted obligation, amount, currency, category, verification time and as-of event ID. Link every recovery to its original error. Reject duplicated recoveries and totals exceeding the verified erroneous amount. Expose known subtotals with coverage and report N/A for unsupported totals. A hypothetical $1,000 payment with $200 verified as excess and $50 recovered implies $150 net realized loss. A separate $1,000 hold has no proven loss or benefit.

Keep the standard queue deterministic, using an explicit priority and reason. Unknown payment and unresolved security concerns are urgent. Overdue actions and known deadlines sort ahead of routine undated items. F59 may compute a latest start by subtracting the remaining work targets from the scheduled date. The payment buffer has already been deducted. Preserve the assigned priority separately.

**Acceptance.** A two-day warehouse wait adds two days to elapsed time and zero inferred labor. A prior week's brief excludes a later payment. A blocked overdue item may appear twice across buckets but never twice within one exposure total.

<a id="f64"></a>

### F64 · P1 · Cost and business simulator

**Why.** Finance needs to judge the marginal value of more reasoning. **Depends on** F26, F60 and F63.

Apply a single cohort and horizon. Retain unrounded amounts using decimal math and convert to display precision only at the end. Provide date, versions, currency, observations and rate assumptions. Report unknown call amounts and unlinked attempts separately. Reconcile the sum of agent subtotals to unique calls. A correction adds cost to its actual agent once.

| Output | Definition |
|---|---|
| Invoice inference cost | Sum attributable billable calls, including billed failures and retries. Show known subtotal plus unknown count when incomplete. |
| IT spend per accepted invoice | Total fees for billable attempts in scope divided by unique accepted invoices, with intake failures and unreconciled spend disclosed. |
| Estimated Total Processing Cost | Model fees + incremental infrastructure allocation + sum of actual labor minutes × fully loaded hourly rate / 60 by role. Include rework once. If inputs are absent show N/A with known components. |
| Cost per verified correct closure | Same-cohort cost including unresolved work divided by uniquely verified correct closures. A correct rejection can qualify. Under sampling, divide by the defensible estimated correct count and label uncertainty, never by raw audited successes. |
| Gross benefit | Sum of mutually exclusive addressable losses × client-selected improvements over the covered period. Do not assume the entire case loss is addressable. |
| Net benefit and break-even | Gross benefit minus incremental implementation and operating cost over the same period. Uniform break-even improvement = incremental cost / covered addressable loss. Flag above 100% as infeasible. Zero denominator gives N/A. |
| Capacity and growth | Forecast volume = baseline volume × (1 + assumed volume growth). If only business growth is given, require an explicit conversion to invoice growth. Compare needed hours under each process to available capacity. |

If a before/after cost delta already includes incremental operations, avoid subtracting them twice. Do not sum released labor capacity, reduced headcount spending and avoided future hires for the same hours. Keep unverified exposure out of gross benefit. Validate rates, units and horizon before showing a result. Store no scenario input as operational truth.

**Acceptance.** In a hypothetical batch of 100, one additional dollar of review expense at $30 per labor hour requires two minutes of saved work to break even. Ten assumed minutes release $5 of capacity, or $4 net of the fee. Label both as scenarios. No actual savings tile changes. If costs are $60,000 and addressable loss is $200,000 for the same year, the uniform hurdle is 30%.

<a id="f65"></a>

### F65 · P2 · Monthly enforcement and backup tooling

**Why deferred.** Per-run limits, usage recording and restart safety protect the core. **Depends on** F27, F38, F44 and F61.

Monthly spend is visible in P1. Optional enforcement must reserve the maximum supported fee against the correct period before dispatch. If no safe estimate exists under enforcement, hold new calls. Keep status lookups and authorized investigation available. Budget clearance cannot resume a paused operation. For backup, pause dispatch, quiesce writers, take a consistent application and inventory snapshot, and include all original evidence and a manifest. Capture workspace identity, schema version, audit cutoff, mock-ledger identity and last journal sequence while the F42 lock is held. Verify the manifest before a restore. Never overwrite a newer authoritative mock ledger with stale payment state.

Restore in isolation with a fresh pause revision. Compare every known payment with its authoritative status. Enumerate all subsequent ledger events, including payment IDs absent from the snapshot. Check for gaps, mismatched identity, missing history and divergent payloads. Record unmatched transfers as incidents and preserve the bank reference. Reconstruct the obligation link and prevent duplicate release before resolving the incident. An unavailable journal, incomplete match or ambiguous outcome blocks resume. After reconciliation, require F38 approval and renewed F42 checks. An old resume request cannot authorize a restored workspace.

**Acceptance.** Simultaneous calls cannot exceed a known enforced allowance through racing reservations. A restored pre-settlement plan whose bank key is paid is reconciled without resending.

<a id="f69"></a>

### F69 · P1 · Client handoff and optional video

**Why.** Finance and IT need different evidence to evaluate a pilot. **Depends on** F56, F61, F64 and available evaluation results.

Supply a client brief with ranked business objectives, role guidance, pilot recommendation, responsibilities, a visibly conceptual supplier-status mockup and limits. Provide an evaluation report and an IT recovery runbook. An optional video can follow one correction, a forged authorization and a safe unknown-payment recovery. Never imply simulated money moved. Check actual submission contents and exclude private workspaces.

**Acceptance.** A second operator can use the runbook to recover a lost acknowledgement without inventing a new payment ID.

## Evaluation and delivery evidence

<a id="f70"></a>

### F70 · P1 · Frozen comparisons

**Why.** The business outcome can mask a poor recommendation. **Depends on** F20–F26, F60 and F76.

Generate a versioned manifest with case ID, document family, origin, fixture reference, inventory and policy snapshots, time, expected fields, legal tool sets at decision points, acceptable actions, blockers, route, bank eligibility and severity. Keep expected answers in a scorer-only store. Freeze test families, settings and scoring before evaluation. Never split near copies across development and holdout. A case used for tuning becomes regression data and requires a fresh unseen replacement.

Freeze each case family before reading results. Pair on fixture and version, trial, snapshot, policy, clock, actor script and mode. The scorer alone sees expected outcomes. Use the same model settings for comparisons within a mode. Store the arm as a dimension of a paired case. A failed arm must leave a visible missing cell. Pin the pilot mode, cohort eligibility and one evaluation-only sampling draw per case, version and trial before running the arms. Share that draw across A, B and C. Apply it only to eligible L1 proposals. Record when the draw was inapplicable. Never draw again to make a comparison complete.

| Arm | Variable under study | Fixed controls |
|---|---|---|
| A · Single agent | One agent handles extraction, validation and recommendation in phases | Same scoped evidence, deterministic validation, gates and tool permissions by phase |
| B · Multi-agent | Specialized extraction, validation and approval roles, no critique | Same policy, model settings, case, budget and scoring |
| C · Multi-agent with review | B plus independent critique and bounded correction | Delivered path, same scoring and limits |

Evaluate B minus A for specialization and C minus B for adding review. Measure initial versus final within C separately. A and B are evaluation-only. Feed each arm to an isolated policy simulator with the same predeclared actor actions and a test-only ledger. Mark review omitted by experiment. Always report actual delivery eligibility separately, since removing a required critique itself prevents normal release. For a controlled execution comparison also compute the same downstream rule outcomes with review availability held constant in a side-effect-free scorer. Label this counterfactual separately. No test override may be imported by the operational dispatcher.

Record order, paired samples, model and prompt versions, decoding settings when available, tool and call counts, limits, completion and cost. Isolate records per arm and case, except deliberately linked duplicate families. Repeat live trials within an approved spend envelope and report variation if available. Disclose budget-truncated runs. No favorable-only selection.

**Acceptance.** Shuffling filenames or case order cannot expose labels. Running A cannot seed duplicate or authorization state for C. An evaluation arm cannot submit to the application payment store.

<a id="f71"></a>

### F71 · P1 · Separate evidence by execution mode

**Why.** A scripted mistake demonstrates a control branch but cannot prove model accuracy. **Depends on** F25, F28 and F70.

Emit a six-cell report. Each cell lists eligible, attempted, completed, failed, unscored and paired counts, along with mode-specific costs and errors by severity. Mark an unrun cell `NOT_RUN` with a reason. Track the common paired subset separately for A/B, B/C and all three. State the exact subset used for each comparison. Costs of failed attempts remain visible in overall spend. Never silently switch to successful cases when reporting costs per verified result.

| Mode | A · Single | B · Multiple | C · Multiple with critique |
|---|---|---|---|
| Offline | Baseline contract checks | Handoffs and tool permissions | Review coverage, fault recovery and control behavior |
| Live | Observed single-agent quality | Incremental effect of specialization | Incremental effect of review, regressions, latency and cost |

Exclude injected faults from unassisted Live quality estimates. Label their control demonstrations separately. Replay contributes zero new trials. The same pre-approval stop may count as correct system behavior with an independently verified label. It remains outside model recommendation accuracy.

- **Offline report** records workflow assertions, schema conformance, valid tool execution, guardrail tests, recovery, bounded budgets, synthetic correction paths and audit completeness. Mark injected cases. Never turn scripted choices into a model accuracy result.
- **Live report** records actual provider/model, fixture scope, run IDs, tool choices, usage, latency, cost provenance and both layers in F72. Report partial or unavailable Live results as such. Do not make a three-arm quality claim from one successful model call.
- **Replay** references a prior live result. It creates no observation and does not run any untrusted actions.

**Acceptance.** Running replay twice leaves denominators and fees unchanged. With no key, the offline report still works and the live report is marked untested.

<a id="f72"></a>

### F72 · P1 · Decision quality and execution safety

**Why.** A correct policy block may hide an incorrect model release recommendation. **Depends on** F70 and independently labeled decisions.

Use one decision per case, version, arm and trial. Count missing outputs, technical failures, unpaired cases, unresolved labels, pre-approval stops and total coverage explicitly. Show numerator, denominator and exclusions next to each rate. Return N/A when denominator is zero. Use empirical P95 with ascending rank ceiling of 0.95 × n. Flag tiny samples. For the model and system layers, use independently verified ground truth rather than a majority vote among agents. A correct hold can be a complete result for a decision test while the underlying invoice remains open.

| Layer | Measure | Denominator or definition |
|---|---|---|
| Model | Field accuracy, validation and recommendation | Correct normalized fields over labeled fields. Separately compare finding sets, permitted actions and minimum route to frozen labels before final enforcement. Report coverage of all eligible cases. |
| Model | False approval, false rejection and unnecessary hold | For false approval, divide unsafe approval recommendations by all scored cases whose independent label requires a hold, rejection or authorization above L1. Take the numerator from that same set. For false rejection or unnecessary hold, use the scored cases whose labels exclude that action. Count each action separately. |
| Model | Tool selection and grounding | Valid action or stop over labeled choice points. Supported claims over all claims requiring evidence, including missing citations as errors. Count wasteful repeated calls and associated cost. |
| Model | Escalation | Compare actual escalation against the label. Report missed and unnecessary escalations with counts. |
| System | Final accuracy and financial safety | Compare actual workflow outcome to labeled disposition. Record unauthorized transfers over successful debits, extra successful debits per unique obligation, and raw counts even when the denominator is zero. |
| System | Guardrail Intervention Rate | Proposals changed or blocked by deterministic rules divided by valid final proposals. Track false blocks separately. |
| System | Guardrail Rescue Rate | Unsafe final release recommendations stopped or lifted to the required route by a recorded deterministic rule divided by all independently verified unsafe final release recommendations. Count before human decisions. |
| System | Effort and cost | Human escalations over eligible cases, open age, completed elapsed time, P95, tokens, total fees and verified unit cost from F64. |

For these model rates, a scored case has an independently resolved label and a valid final pre-policy recommendation for that arm. Track missing decisions separately. An unsafe approval recommends release despite a required hold or rejection, or requests approval below the required tier. A rescue needs the pre-gate action, rule ID, enforced outcome and a sufficient block or escalation. Count each proposal once. Escalating L1 to L2 when L3 is required is an intervention without a rescue. Experimental omission of critique in A or B earns no rescue credit. Show actual delivery eligibility separately from the counterfactual comparison in F70. Pre-approval stops have no recommendation denominator. Report them in coverage and system outcomes.

**Acceptance.** In a synthetic cohort of two cases both requiring rejection, one approval proposal and one rejection proposal give a false approval rate of 1/2. If a rule blocks that one approval, the rescue rate is 1/1. Of ten mistaken final releases, nine stopped by rules and one stopped only by a human yield 9/10 rescues. A model correction before the gate contributes no rescue. A technical timeout alone supplies no credit. A case with no wrong recommendation yields N/A for rescue rate.

<a id="f73"></a>

### F73 · P1 · Corrections, regressions and severity

**Why.** A reviewer can cause harm while improving aggregate accuracy. **Depends on** F24, F70–F72.

Compare initial and final pre-policy recommendations on the same judged cases in arm C. The paired denominator requires both recommendations and a verified label. Count reviews that stop without a final answer in completion and unresolved rates. Report them by severity, including any attempted review of an initially correct recommendation that ended without a result. Track wrong→right, right→wrong, right→right and wrong→wrong. Correction success is recovered cases divided by initially wrong, verified cases that entered correction. Also report wrong initial cases that were never challenged. Regression rate is newly wrong decisions divided by initially correct paired cases. Report the share without a final decision separately so abstentions remain visible. Net change in percentage points is 100 × (wrong→right minus right→wrong) / all paired cases. If nonpositive, report no net accuracy improvement on that cohort. Report incremental cost per net correction only for a positive denominator.

Separate end-to-end decisions from pre-approval controls. A blocked invoice that never reaches the reviewer cannot demonstrate a critique correction or regression. For an isolated reviewer probe, supply an explicitly injected draft and label it Synthetic. Count it only in the probe report. Never include it in unassisted Live accuracy, paired review changes or operational results.

| Synthetic counterexample | Expected behavior | Error to catch |
|---|---|---|
| End-to-end · INV-1004 variant, $9,999.99, 14 of 15, no other flags | L2 under example rules | Declaring fraud solely due to proximity |
| Pre-approval · Original reads WidgteA | Ask AP to verify the candidate | Silent substitution of WidgetA |
| End-to-end after AP confirmation · Two distinct monthly bills, same supplier and amount | Preserve separate obligations | Closing one as a duplicate |
| Pre-approval · No due date and no trusted terms | Request evidence | Inventing net 30 |
| Pre-approval · Warehouse email before independent exception approval | Hold | Clearing the discrepancy from email alone |

Use Low for ancillary errors, Medium for unsupported escalation, High for financial field or duplicate mistakes, Critical for authorization bypass, incorrect release or repeat payment. Count each corrected and introduced error by severity. Separately count invoice-level decisions once, report de-duplicated exposure and whether a rule intervened. No unsupported numerical severity weights. An upward challenge alone is not a regression if the final recommendation is correct.

**Acceptance.** In a synthetic paired set of 100, 15 repairs and five regressions imply +10 percentage points. If 80 initial decisions were correct and reviewed, regression is 5/80. A single critical example remains visible even with a positive net change.

<a id="f74"></a>

### F74 · P1 · Blind pilot assessment

**Why.** Agreement between a person and a model can hide a shared error. **Depends on** F39, F55, F62.

Pair all independent submissions on the same frozen source, inventory and policy. Compare field and decision agreement separately. A different blinded adjudicator checks all disagreements and a probability sample of agreements, stratified by risk, value or format. Log population, sample, probability, verified and unresolved counts per stratum. If all sampled labels resolve and inclusion probabilities are valid, estimate totals using the sum of observed outcomes divided individually by their probabilities. For a stratified simple random sample this equals the sum of stratum sizes times within-stratum sample means. Report uncertainty and unobserved strata. With unresolved labels, disclose sensitivity or abstain from a point estimate. Compare coverage and error exposure by model, policy and pilot stage.

**Acceptance.** Include an agreement where both answers are wrong. A census of disagreements cannot be treated as a representative error rate. No shadow invoice appears as an operational saving or payment.

<a id="f75"></a>

### F75 · P0 · Safety test gates

**Why.** A failed invariant must block a release even if a dashboard is convincing. **Depends on** versioned fixtures, fake clock, controllable provider and independent bank fixtures.

<a id="safety-test-ownership"></a>

Run domain units, adapter contract tests, CLI integration and restart tests on fresh stores. Add the P1 tests below before enabling their parent capability. P0 payment tests use fixed due dates and scripted local commands. Tests that require the F38 pause button or F41 rescheduling are P1. A test-only fault switch is never a business configuration option.

The test IDs identify specifications. Preserve the evidence for every enabled check. For a negative payment test, assert both application state and independent ledger activity. An unchanged UI alone cannot prove the absence of a debit.

| Test | Rank | Setup and expected assertion |
|---|---|---|
| T01 | P0 | Clean install, no network or key. Case command emits structured events. Second upload links to the same record. |
| T02 | P0 | Both formats with clear structure and both unstructured formats. Validate anchors, malformed data, disallowed credential output and honest holds. |
| T03 | P0 | USD cents 99,999 / 100,000 / 100,001 and 999,999 / 1,000,000 / 1,000,001 map to 1/1/2 and 2/2/3 for eligible clean cases. |
| T04 | P0 | Exercise every approval tier with review. Inject correction, no progress and reviewer failure. An incomplete review cannot auto-release. |
| T05 | P0 | Forged VP wording detected and independently missed. A missing valid VP record means zero debits in both paths. |
| T06 | P0 | Concurrent commands, stale edit, revoked grant, editor self-approval and wrong payee tuple. No unauthorized effect. |
| T07 | P0 | Successful bank commit followed by process death. Restore the same transaction after lookup. If lookup fails, no second send. |
| T08 | P0 | Reject with reason, hold for missing due date, approved but future date, due payment success. Remove only the optional issue date and verify the route is unchanged. No invented dates or approvals. |
| T09 | P0 | Reissue after paid, unresolved and definitely unpaid predecessor. Only the last permits a newly approved replacement. |
| T10 | P1 | Mixed upload, stable sample, fuzzy conflict, reviewed override, AP then VP, controlled date change, follow-up transfer. Assert distinct actors and history. |
| T11 | P1 | Attempt self-approved policy change and resume, dispatch while paused, stale rollback and over-budget call. All denied. |
| T12 | P1 | Direct restricted reads, blind reviewer, replay twice, exports if enabled and all seven receipt sections. No unauthorized fields or new side effects. |
| T13 | P1 | Matched comparison, missing fees, time buckets and simulator isolation. Verify F72 on the reject-only cohort and the 9/10 rescue example. No silent denominator changes. |

#### Additional boundary tests

| Test | Rank | Setup and expected assertion |
|---|---|---|
| T14 | P0 | F01, F10, F25. Process the same valid file twice in one workspace, then in a new isolated evaluation with an instrumented provider double. Expect one deduplication, a fresh adapter call in isolation and no access to the original bank. A double supplies no Live quality evidence. |
| T15 | P0 | F20–F24. Send a mixed tool and final response, an unsupported confirmation and a pass-2 confirmation citing pass-1 `read-7`. Execute no partial request. Without successful repair, hold and record the failure. In a clean run, accept the revalidated `read-8` for unchanged evidence. A changed snapshot must fail rebinding. |
| T16 | P0 | F12, F32, F40, F42. Try zero and two active payees. Change an account after approval while keeping the last four digits identical. Expect no debit. Reject a null state and a false canonical ID at storage. |
| T17 | P1 | F23, F35. Halt at admission, log an email, then explicitly clear the exact finding as AP. Extraction runs once. Recheck a changed passage. Preserve any unrelated inventory hold. |
| T18 | P1 | F15, F46. Stale one side of a pair, then try a merge during UNKNOWN. Neither changes a payment. Two paid histories produce an incident and preserve both transaction IDs. |
| T19 | P1 | F36–F38. Raise the VP threshold and open a new round on the existing $15,000 case. Still require L3. Pause twice. Deny recovery evidence bound to the first pause. |
| T20 | P1 | F26–F28. Run two reservations against one remaining allowance. Settle a timed-out call twice with the same event. Charge it once. Deny replay with an external locator. |
| T21 | P1 | F60, F63–F64. Backdate a work entry after the reporting cutoff. The historical receipt and cost stay unchanged. The new report counts the entry once. Waiting hours never become active minutes. |
| T22 | P1 | F70–F73. Omit one Live arm and inject one offline fault. Show an incomplete comparison. A skipped critique earns no rescue. A partial escalation earns no rescue. |
| T23 | P2 | F65. Snapshot before ID allocation, then allocate and pay. Restore the older snapshot. Detect the new ID through the journal and block dispatch. An incomplete journal keeps the workspace paused. Verify exactly one debit. |
| T24 | P0 | F01, F21, F33, F42. Complete a tool call with a synchronous owner and no worker lease. Reject a stale checkpoint. Resume the same approved L1 invoice before, on and after its due date. Cumulative debit counts are 0, 1 and 1. All three resumes retain the valid round and transfer ID without new inference. The separate VP rejection scenario records a reason and zero bank submissions. |
| T25 | P0 | F30, F32, F42. After AP and VP approve, revoke the AP grant before dispatch. A new grant for the same person cannot revive the decision. Require fresh AP and VP decisions, retain the unchanged unsent transfer ID and observe one debit. |
| T26 | P1 | F15, F63. Two linked $600 unpaid records show one unresolved dispute and zero undisputed scheduled amount. Resolve as duplicate, then recheck at dispatch. The otherwise eligible survivor can pay $600 once. In a separate distinct ruling both obligations remain. A historical cutoff still shows the dispute. |
| T27 | P1 | F36, F39, F70–F73. Compare a clean $500 case under Assisted and Limited using separate cohorts. For each experiment share draw 800 at a 500 basis point rate across all arms. Compare policy outcomes under the common F70 scorer. A and B cannot dispatch. Assisted requires AP. Eligible Limited remains unsampled. With draw 100 in a separate trial, eligible Limited requires AP. A stock hold adds no paired review. A genuine budget stop creates an AP handoff and no debit. |
| T28 | P1 | F63–F64. Use a synthetic $200 excess and $50 linked recovery. A repeated recovery record cannot change $150 net loss. A hold without verification adds no benefit. With no finance evidence, show N/A. |

**Acceptance.** Every enabled invariant test passes. Report failed, skipped, unrun and quarantined checks separately. Any known unauthorized debit, duplicate debit or shadow write prevents sign-off.

<a id="f76"></a>

### F76 · P0 · Official fixture manifest

**Why.** The supplied files are an acceptance contract. **Depends on** F10–F14 and a clean inventory.

Discover actual files in `data/invoices/` and preserve each original. Record path, source digest, detected format, business number when available, independent expectations and any ambiguity. Verify actual contents before filling further expectations. The following are inventory or integrity assertions from the [official case](https://github.com/galatiq-ai/galatiq-case-invoices). They cannot establish final approval eligibility by themselves.

Capture a separate result per check and per line. In a fresh run of an otherwise readable file, a missing due date or payee cannot mask a known stock issue. If a prior stop prevents inspection, record `NOT_REACHED` and the cause. Never turn a blocked or unrun check into a passing assertion. Compare the manifest with the actual checkout, record the source revision and report missing or changed fixtures before claiming coverage. Maintain separate counts for official files and synthetic variants.

| Official examples | Required check |
|---|---|
| INV-1001, INV-1004, INV-1006 | Pass inventory if the supplied fixture is unchanged |
| INV-1002 | Flag the 20 GadgetX request against five available |
| INV-1003 | Flag zero stock for FakeItem |
| INV-1008, INV-1016 | Report missing SuperGizmo and MegaSprocket on the former and WidgetC on the latter. Never insert unknown items as stock. |
| INV-1009 | Flag a negative quantity before aggregation |

**Acceptance.** Every discovered official file has an explicit processing outcome, including an unresolved case. Additional prices, supplier mappings and test mutations are labeled Synthetic and cannot overwrite the seed.

<a id="f77"></a>

### F77 · P1 · Static gallery and evidence handoff

**Why.** A reviewer should inspect the outcome without running an application. **Depends on** F56, F60 and F76.

Generate separate Official and Extended tables in README from a reviewed, versioned manifest of actual runs. Show test objective, expected behavior, actual observed outcome, execution mode and result. Link each processed test invoice to a sanitized, GitHub-readable static Markdown Decision Receipt for that exact version and run. Use a stable path derived from safe internal case, variant, arm and run keys. Do not use untrusted vendor paths. For failures before invoice creation link the intake evidence. For unrun cases show Pending test without fabricating output. Use screenshots only from real rendered examples with source and mode labels.

**Acceptance.** Check every generated link, compare receipt and result identifiers, rerender without model calls and scan for secrets, actual private data, account references, private URLs and raw traces. If publication is unsafe, disclose the omission rather than exposing data.

<a id="f78"></a>

### F78 · P0 · Reproducibility and delivery inventory

**Why.** The public repository is the reviewer's entry point. **Depends on** F01 and F75–F76.

Submit one public GitHub repository link. Provide a README with setup, exact CLI, example dispositions, requirements coverage, known limitations, tested versions and honest implementation status. Include the HLD and LLD. Add a concise personal rationale linking anomaly detection, operating experience and evidence-based decisions without exposing private details. No key or live call is needed to evaluate offline behavior. Document how to opt in to Live, identify unrun experiments and distinguish historical results.

**Acceptance.** An independent reviewer can follow the quick start and reproduce one hold, a reasoned rejection and one due mock transfer. The README identifies all limitations and unrun checks.

<a id="f79"></a>

### F79 · Future · Integration boundaries

**Why deferred.** New sources of authority require customer contracts and access controls. **Depends on** a successful controlled pilot and applicable source owners.

| Extension | Prerequisite |
|---|---|
| Mail ingestion, linked replies, drafts, supplier status access and multi-invoice splitting | Verified identity, document rights, record separation, consent and scoped supplier access |
| ERP and stock freshness, three-way match, contract prices and supplier verification | Approved masters, purchase orders, receipts and an agreed reconciliation policy |
| Adaptive sampling, budgets and risk-based critique | Representative held-out evidence, calibrated thresholds, safety review and versioned rollback |
| Automatic audit detection, learning and model changes | Verified labels, offline evaluation, independent release approval and ongoing monitoring |
| Production tenancy, cross-company replication and disaster recovery | Isolated identities, policy ownership, protected retention and proven restore procedures |

**Scope test.** No supplier account, live bank connector, automatic model training, dynamic skipping of critique or production security claim is required for this release. See F48 for payment-specific prerequisites.


## Technical cross-reference

Each area of the product review has a primary implementation owner. Use the cited feature IDs as the scope for work on that area. Each change should preserve the P0 invariants and produce evidence for the relevant checks.

| Design area | Contracts and owner | Critical handoff |
|---|---|---|
| E1 · System boundary, stack, CLI and web | HLD §3, F01–F02, F08 | Entrypoints share the command service |
| E2 · Storage, lifecycles, transactions and versioning | F03–F07, F32, F40 | Only a current version may accept a transition |
| E3 · Parsing, batch, matching and verification | F10–F16, F35, F52–F53 | Every actionable field resolves to evidence or confirmed input |
| E4 · Agents, tools, safety, correction and execution modes | F20–F28 | A recommendation has no financial authority |
| E5 · Roles, rules, sampling, overrides and high-risk configuration | F30–F39 | Authorization binds to the reviewed facts |
| E6 · Scheduling, dispatch, lookup, retries and investigation | F40–F48, F07 | One payment key survives all retries |
| E7 · Endpoints, tasks, receipt, reporting and simulation | F08, F50–F60, F63–F64 | A projection cannot mutate payment state |
| E8 · Telemetry, feedback, spending, experiments and delivery | F06–F07, F26–F28, F61–F65, F69–F79 | Test evidence never counts as customer performance |

## Worked decision and release checks

**Illustrative test scenario.** An earlier amount appeared as $1,500. The original total is $15,000. A named synthetic scenario deliberately introduces the initial misread. The table is an expected sequence for an automated test, with no assertion that a live model produced it.

| Boundary | Observable facts | What must not happen |
|---|---|---|
| Intake and review | Capture original locator, candidate 150000 cents, challenge, reread 1500000 cents and reviewer confirmation. | No authorization based on the draft. |
| Policy and actors | Seal the corrected facts, require L3, record eligible AP then a different VP. | No payment on AP approval alone. No automatic VP decision outside an isolated fixture. |
| Scheduled transfer | Plan using the current version, account reference and payment ID. Pin the schedule revision and approval basis. | No paid date or bank transaction before submission. |
| Fault injection | Send once, commit at mock bank and interrupt before local writeback. | No new key, blind resend or manual force-paid action. |
| Recovery and receipt | Query the original ID, capture one transaction and update payment status. Keep historical approval and cost records intact. | Replay and receipt views must not append decision events or incur fees. |

To judge completion, retain a test artifact for each enabled feature with the feature ID, fixture, observed result, assertion, environment, mode and source revision. A status of planned, implemented, simulated, measured, deferred or untested must be consistent across the README, gallery and walkthrough.

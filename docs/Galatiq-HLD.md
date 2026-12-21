# Acme Payables | High-level design

**Galatiq · Lead FDE case**  /  Design revision 3.1  /  19 December 2026  
**Status**  Proposed local prototype. Payments are simulated. No deployment, benchmark or customer savings are claimed.

> Every invoice gets a decision receipt. A reviewer can trace a disputed amount to the original document, see what changed the approval path and verify whether money was ever sent.

**Reading path**  [Business case](#1-business-case) · [Priorities](#2-scope-and-priorities) · [Architecture](#3-architecture) · [Walkthrough](#4-follow-one-invoice) · [Controls](#5-authority-and-failure-boundaries) · [Evidence](#6-how-to-test-the-business-case) · [Rollout](#7-rollout-and-handoff)

Use the [delivery map](Galatiq-LLD.md#delivery-map) for build order and the [ranked feature directory](Galatiq-LLD.md#feature-directory) for contracts, failure behavior and acceptance scenarios. The [Galatiq case brief](https://github.com/galatiq-ai/galatiq-case-invoices) defines the assignment. The proposed financial controls, operating views and defaults below are design choices for Acme to validate.

## 1. Business case

Acme is a manufacturing company backed by private equity. Accounts payable (AP) receives inconsistent supplier documents, rekeys data, checks a legacy inventory snapshot, chases approvals by email and requests payment. The case reports **$2 million in annual losses, a 30% error rate and five days of delay**. The loss mix, units of the error rate and stages of that delay remain unknown.

The first client conversation should establish which losses are recoverable. A $15,000 invoice held for verification represents exposure. Its face value cannot be booked as savings. A two-day wait for a warehouse reply adds elapsed time without adding 48 hours of labor.

| Proposed business priority | What the design changes | Evidence to request from Acme |
|---|---|---|
| 1. Reduce handling and rework | Extract once, show source evidence and route unresolved cases to a named owner. | Volume by format, time spent per task, repeat touches, loaded hourly rates and planned hires. |
| 2. Prevent financial leakage | Detect repeats, separate edits from approval, verify authority again at payment. | Disputed and recovered amounts, duplicate settlements, corrections and written authorization policy. |
| 3. Manage cash and growth | Schedule against due dates, expose blocked obligations and model volume growth. | Due and paid dates, banking calendar, terms, growth assumptions and missed-payment costs. |

**What would change this order?** If independently verified losses cluster in duplicate payments, start the pilot with duplicate controls. If most delay is planned cash management, focus the pilot on unplanned waits. The CFO selects the target using recoverable value, risk and implementation effort.

## 2. Scope and priorities

### Delivery order

| Rank | Deliverable | Reason to build it in this order |
|---|---|---|
| **P0 · Release gate** | Local CLI, four formats, inventory SQL, evidence, tool-using agents, critique, deterministic authorization, safe simulated payment, restart recovery, structured output, basic receipt data, tests and README. | A reviewer must be able to run the entire workflow and inspect its decisions without credentials. A failed safety test blocks release. |
| **P1 · Planned product** | First, the AP work queue, side-by-side evidence, Decision Receipt, role-specific review and test gallery. Then controlled operations, cost views, pilot assessment and comparative evaluation. | Makes the controls usable and the AI's incremental value testable. Complex controls default to a hold while their workflow is unavailable. |
| **P2 · Conditional** | Dynamic ranking, SLA alerts, richer trends, finance and audit exports, monthly enforcement and backup commands. | These improve scale and convenience. Remove them before narrowing the verified core. |
| **Future** | Live mail, supplier access, ERP and bank connectivity, three-way matching, full reconciliation, adaptive AI policies and multi-company rollout. | Each needs new data, trust boundaries or customer approval. |

The [LLD](Galatiq-LLD.md) splits essential controls from the interfaces that administer them. For example, a fixed approval floor ships with P0. A configurable floor with independent change approval belongs to P1. Missing configuration support can never remove the fixed floor.

### Three release decisions

| Decision | Evidence required to move forward | When it fails |
|---|---|---|
| Can we trust the inputs? | Trace a field to its source in all four formats. Explain a stock discrepancy and link a re-upload. | Hold with a specific missing fact, source and owner. |
| Can we trust the decision? | Compare a supported correction with an unnecessary challenge to a correct amount. Demonstrate an attempted approval without authority. | Preserve the draft and prevent release. Show which check failed. |
| Can we trust the transfer? | Demonstrate a due debit, then interrupt the process after bank acceptance and recover the same transaction. | Stop further attempts for that obligation until the outcome is established. |

These are the three P0 [delivery gates](Galatiq-LLD.md#delivery-map). The implementation starts with intake. The product walkthrough starts with the receipt.

### Demonstration order

1. **Show the receipt first.** A source-backed correction from $1,500 to $15,000 changes who must authorize the payment. Open the highlighted total and compare the two recommendations.
2. **Show the boundary.** A synthetic invoice claims VP approval in its notes. Show the absence of a valid authorization, the hold and zero bank submissions. In a second run, force a detector miss on a $25,000 invoice. The missing VP decision still prevents payment.
3. **Show the cost of the extra check.** Compare paired decisions, false interventions, cost and time. Label injected errors, measured results and hypothetical labor savings separately.

The website opens on the user's work. The README opens on the technical evidence. The client brief starts with the operational problems and a pilot proposal.

### What the reviewer can inspect

| Review criterion | Inspect first | Pass condition |
|---|---|---|
| End-to-end behavior | [F01](Galatiq-LLD.md#f01), [F33](Galatiq-LLD.md#f33), [F76](Galatiq-LLD.md#f76) | One command produces a traceable disposition. A separate fixture reaches a confirmed simulated debit. |
| Code quality and recovery | [F04](Galatiq-LLD.md#f04), [F44](Galatiq-LLD.md#f44), [F75](Galatiq-LLD.md#f75) | A stale write has no effect and a lost response does not duplicate payment. |
| Agent behavior | [F22](Galatiq-LLD.md#f22), [F24](Galatiq-LLD.md#f24), [F73](Galatiq-LLD.md#f73) | A trace distinguishes independent tool evidence, model corrections and rule interventions. |
| Scope and usability | [F51](Galatiq-LLD.md#f51), [F56](Galatiq-LLD.md#f56), [F77](Galatiq-LLD.md#f77) | An operator can find the next action and a reviewer can inspect the same outcome from a static receipt. |
| Business impact | [F64](Galatiq-LLD.md#f64), [F74](Galatiq-LLD.md#f74) | Scenario economics and independently observed results have different labels and denominators. |

### People and responsibilities

| Stakeholder | Job in this design | Access boundary |
|---|---|---|
| AP staff and managers | Resolve exceptions, correct values, assign work, track follow-ups and review eligible invoices. | Only separately authorized staff approve. Editors cannot approve their edits. |
| VP approver | Inspect AP sign-off and source evidence, then approve, reject or return one invoice. | No mass authorization. A VP cannot fill both stages. |
| CFO | Read the weekly cash brief, drill into obligations and model outcomes. | Read-only financial data. Scenario changes stay separate. |
| IT | Recover jobs, investigate unknown payments with AP, monitor spend and technical health. | Technical access grants no financial approval. |
| Auditor | Reconstruct the effective policy, evidence, exceptions and authorizations. | Read-only, scoped history. |
| Procurement | Verify purchasing terms externally. | AP records replies. No login. |
| Warehouse | Validate delivery or explain stale stock externally. | An email cannot clear a hold by itself. |
| Supplier | Resolve missing details and request payment updates through AP. | No portal in this release. Show a future mockup in the client brief. |
| PE investors | Review verified impact and scenarios through the CFO. | No separate account or raw operating records. |

## 3. Architecture

### Deployment and ownership

Use a **single-host modular Python application**. Both entry points call the same command handlers. A local worker can run the handlers in a separate process for browser jobs. The CLI drains its own work synchronously until a decision, wait or terminal outcome. No cloud services, browser build service or external queue are necessary for the offline path.

```mermaid
flowchart TD
    CLI["Local CLI"] --> App["Application commands and permissions"]
    Web["Role views and HTTP API"] --> App
    Worker["Local worker"] --> App
    App --> Intake["Ingestion and source evidence"]
    App --> Flow["Agent coordinator"]
    Flow --> Tools["Scoped read tools"]
    Tools --> Intake
    Tools --> Inv[("Inventory snapshot")]
    Flow --> Engine["Offline simulator or opt-in Grok"]
    Flow -->|Proposal| Rules["Policy and evidence checks"]
    App -->|Authenticated decisions| Rules
    Rules -->|Unresolved| Hold["Hold with owner"]
    Rules -->|Authorized| Plan["Schedule simulated payment"]
    Plan --> Gate["Recheck eligibility at dispatch"]
    Gate -->|Changed| Hold
    Gate -->|Valid and due| Bank[("Independent mock bank")]
    App --> Store[("Workflow, audit and usage")]
    Store --> Views["Receipts and reports"]
    Store --> Export["Review and sanitize a live trace"]
    Export --> Replay["Read-only replay"]
```

Arrows show responsibility and information flow. Only application handlers commit business state. The agent coordinator returns a proposal. The payment dispatcher alone holds access to the mock bank's write operation. The replay reader has neither capability.

| Boundary | Owns | Deliberate limit |
|---|---|---|
| Entry points | File intake, identity, API validation and views | Clients cannot set their own authority, payment status or effective policy. |
| Evidence | Original bytes, format-specific anchors, normalized candidates, matching and inventory evidence | Source text is untrusted. Stock never proves receipt of goods or a valid contract price. |
| Agent runtime | Structured tool requests, observations, proposals, review challenges and bounded corrections | Cannot approve, release holds, edit policy or pay. |
| Finance domain | Invoice versions, approval requirements, authorizations, exceptions and payment intent | Revalidates the evidence and identities used for a command. |
| Operations | Jobs, leases, spend reservations, recovery, audit events and projections | A failed model request can leave work for AP or IT. It never grants authority. |
| Evaluation and replay | Frozen fixtures, matched decisions, read-only historical traces, reports and gallery | Independent namespaces exclude test runs from operating metrics. |

### How a local run works

The case entry point is `python main.py --invoice_path=data/invoices/invoice1.txt`. On a fresh workspace it checks the schema and seeds the local stock fixture. Parsing generates references to source regions. The coordinator saves its last completed step, then either routes to an owner or submits a proposal for review. A valid approval schedules the mock transfer. A due transfer is submitted only after the last eligibility check. The final event gives the current disposition and a link to the corresponding receipt. The same steps are available to the browser through authorized application commands.

A reviewer can stop at a real business wait, inspect a recorded case, or select an isolated scenario to advance simulated time and supply explicit demo approvals. A successful software run can end with an invoice on hold. For a scheduled invoice in a persistent CLI workspace, use [F01](Galatiq-LLD.md#f01) to resume the existing obligation when due. Resuming an unchanged plan preserves its valid approvals and payment ID. A re-upload links to the earlier record without dispatching it.

### Engineering choices and trade-offs

| Choice for this prototype | Rationale | When to revisit |
|---|---|---|
| Python, typed application commands and Pydantic boundaries | A small contract separates unreliable extraction from deterministic money handling. A CLI and browser exercise the same domain. | Split deployment units only after observing incompatible failure isolation or throughput needs. |
| FastAPI, Jinja templates, local CSS and small JavaScript modules | Server rendering fits a queue and evidence viewer. Local assets work without a CDN. | Introduce a separate frontend only if interactions justify its build and synchronization cost. |
| Custom persisted state graph with four agents | Explicit evidence and stop conditions are easy to inspect. A shared model can serve different roles. | Consider a workflow framework when parallel branches and durable coordination exceed what the small state machine can safely own. |
| SQLite application store, local file originals, separate inventory and bank databases | One-machine reproducibility and short transactions. Separate bank persistence lets a crash occur between acceptance and local writeback. | Multi-host writers require a shared transactional store, distributed coordination and a contract with the real bank. |
| Deterministic projections for receipts and reports | Every statement links to a recorded decision, with zero additional inference for presentation. | Materialize read models only if measured query latency warrants the extra consistency work. |

The workload is a case prototype with modest local batches. No production throughput, uptime or legal retention claims are implied. Track queue age, database lock time and completion latency before considering a migration. Keep model I/O outside database write transactions.

### Three execution paths and four pilot stages

| Execution path | What runs | What the result can establish |
|---|---|---|
| **Offline** · default | Local responses, real parsing, SQLite tools, workflow and mock bank | Control behavior and repeatability, including injected failures. |
| **Live Grok** · explicit opt-in | Same workflow with consented, minimized model requests. Payment stays simulated. | Observed model quality, calls, latency and attributable cost on the named dataset. |
| **Replay** · read-only | A sanitized historical trace with its original run ID, versions and costs | How that prior run unfolded. No new decisions, tool calls or measurements. |

Pilot stages are a separate axis. **Shadow** keeps human and AI work blind and isolated. **Assisted** sends even an otherwise automatic L1 invoice to AP with the reason visible. **Limited** permits automation for eligible, unsampled low-risk work inside the approved cohort. **Expanded** broadens that scope after review. Every stage respects permissions and stops. Use of a live model never enables live payment.

The sample Live command uses a separate disposable workspace so prior Offline intake cannot suppress a model call. The evaluation runner can simulate outcomes in isolation. It has no access to the operational payment writer.

## 4. Follow one invoice

### Synthetic example · the missing zero

A document contains a $15,000 total. In an isolated scenario an intentionally injected read error yields a non-actionable $1,500 draft. In a normal run, a deterministic check may catch the conflict earlier. The draft suggests AP review, but opens no approval round. The reviewer verifies the total against the same source in the new pass. Only the sealed $15,000 amount creates the AP and VP requirements. The receipt preserves the discrepancy and cites the original location. An injected failure demonstrates orchestration only. A live experiment separately tests whether a model finds the error unaided.

```mermaid
sequenceDiagram
    participant AP as AP reviewer
    participant App as Application
    participant AI as Agent team
    participant VP as VP approver
    participant Bank as Mock bank
    AP->>App: Upload and pin the source
    App->>AI: Supply scoped evidence and rules
    AI->>AI: Challenge the first total and reread
    AI-->>App: Return revised proposal and evidence
    App->>App: Verify facts and compute the route
    alt Ambiguous or incomplete review
        App-->>AP: Hold with reason and next action
    else Verified total requires L3
        AP->>App: Approve current version and round
        App-->>VP: Request independent decision
        alt VP returns or rejects
            VP->>App: Record disposition and reason
            App-->>AP: No transfer scheduled
        else VP approves
            VP->>App: Approve the same version and round
            App->>App: Schedule and recheck when due
            alt Authorized and unchanged
                App->>Bank: Submit immutable payment ID
                Bank-->>App: Return transaction status
            else New hold or changed authority
                App-->>AP: Freeze payment and identify owner
            end
        end
    end
```

### Three cases to check alongside the correction

| Case | Required outcome | What it establishes |
|---|---|---|
| Official INV-1002 requests 20 GadgetX with five in stock | Preserve both quantities and assign verification to AP. Mark critique as not reached. | Inventory checks still run when another field is missing. |
| Synthetic $500 invoice, clean, future due date | Under Assisted, wait for AP. Under eligible Limited automation with no sample, auto-approve after critique. Neither case pays early. | The same invoice can require different actions under different pilot modes. |
| Synthetic $15,000 invoice, VP rejects with a reason | Retain the decision, role and evidence. Record no payment plan or bank call. | A justified rejection is a complete outcome in the [CLI scenarios](Galatiq-LLD.md#f01). |

### What each agent contributes

| Agent | Decision | Evidence a person can inspect |
|---|---|---|
| Extraction | Which source values are reliable and which are candidates? | Values and page regions, lines, cells or JSON paths. |
| Validation | Which discrepancies need additional context? | Stock queries, arithmetic, duplicate comparisons and missing facts. |
| Approval | Which route is justified by the validated facts? | Proposed disposition, policy references and unresolved blockers. |
| Independent AI Reviewer | What evidence would overturn the initial recommendation, including an unjustified rejection? | Agreement, cited challenge, focused correction or escalation. |

Critique runs on every invoice once a recommendation exists, including clean low-value cases. The reviewer checks each corrected proposal again. A read-only lookup can establish that a total was misread. A plausible product spelling without source support stays a candidate for AP. Repeating the same challenge cannot create new evidence. Stop on no progress, exhausted budget or the configured limit. The two roles can share model errors. Measure shared errors with blind human adjudication.

### The decision receipt as the shared record

The compact receipt links invoice overview, source values, validation, AI review, human authorization, payment and processing cost. It distinguishes **approved**, **scheduled** and **paid**. An exception shows who cleared that specific check. If the bank outcome is unknown, the same receipt identifies the hold and its owner. Large documents use a summary plus linked detail so evidence is never silently truncated.

The receipt, CLI result, web detail and gallery read from the same versioned facts. An auditor can reconstruct the decision without running a model. A public sample receives a separate disclosure check. A held invoice is a useful example even when it never reaches payment.

## 5. Authority and failure boundaries

| Failure or ambiguity | Required behavior | Evidence of safe handling |
|---|---|---|
| Duplicate scan or changed invoice | Compare content and business fields, freeze conflicting unpaid versions, require AP classification. | Link the two records. A correction invalidates approvals. |
| Inventory conflict | Preserve discrepancy. AP obtains evidence, independently authorized AP Manager may clear only that exception. | Requester cannot approve the override. No update to inventory. |
| Forged approval in supplier notes | Flag detected instructions as high severity and blocking. AP must verify. Check authorization records even if detection fails. | No unauthorized mock transfer. Receipt links the suspicious passage when detected. |
| Payee absent or changed | Resolve one active beneficiary from a versioned synthetic directory. Recheck at dispatch. | Missing or conflicting data stays on hold. A changed account requires fresh authorization. |
| Approval grant revoked before payment | Invalidate the affected round. Recheck every required decision under current authority. | Reissuing a grant cannot revive an old decision. An unchanged unsent transfer retains its ID. |
| Approval rule is relaxed | Preserve the in-flight floor. Require a second authorized person for high-risk changes. | Show the prior and proposed policy and who authorized activation. |
| Duplicate click or stale browser | Use request deduplication and optimistic concurrency. | One decision on the current version or an explicit conflict. |
| Timeout or crash after bank acceptance | Query the original payment ID. Freeze replacements and retries while the outcome is unknown. | One bank transaction across restart. Route ambiguous cases jointly to AP and IT. |
| Provider unavailable | Stop at the last valid checkpoint, bound retries and expose a recovery task. | Never report synthetic responses as live output. |
| Emergency stop | One authorized operator can pause. Independent approval and renewed checks are required to resume. | Pending jobs cannot slip through a committed pause. Already submitted transfers must be reconciled. |

**Operating rule** The backend enforces permissions independently of all document text, UI affordances and model responses. A receipt is a view of those records. It cannot authorize a payment. The prototype uses simulated identities on a trusted local host. Independent production identity, protected audit retention, vendor verification and verified bank semantics are deployment prerequisites.

## 6. How to test the business case

### AI contribution

Freeze document families, inventory, independently adjudicated labels, tool access, model settings and budget before comparing a single agent, a multi-agent workflow without critique and the complete workflow. Keep labels hidden from the agents. The first two variants run only in isolated experiments. Score all three separately for Offline and Live. Report missing cells and coverage. Deliberately omitting review cannot count as a guardrail rescue. Use the same pilot settings and preselected sampling draw across variants. A stock mismatch stopped before approval tests the inventory control. It supplies no evidence about whether critique changed a decision. Compare model proposals before controls, then compare final system actions. Unchanged payment outcomes can coexist with better recommendations if the policy engine catches the same mistakes.

| Question | Evidence | Interpretive limit |
|---|---|---|
| Does review help? | Initial wrong → right, right → wrong, net percentage-point change, unresolved cases and severity. | Show critical regressions individually. Include cases requiring rejection when measuring unsafe approvals. |
| Do controls work? | Unauthorized and duplicate attempts and successes, guardrail rescues, independent approvals and false holds. | Record actual intervention separately from human correction. |
| Is it economical? | Per-invoice inference, P95 latency, human minutes and total cost per verified correct closure. | Unpriced calls stay unknown. Released hours are capacity until verified as savings. |
| Is the client better off? | Compare matched cohorts for active labor, unplanned wait, due-date performance and net loss. | Pilot outcomes require client data. Agreement alone cannot establish correctness. |

### Business reporting

The CFO's weekly brief answers how much is scheduled, what remains unscheduled or overdue and which obligations need attention. Categories can overlap. A disputed duplicate pair appears once in a separate section until AP classifies it. Settled transfers remain visible even during a dispute. IT can attribute model cost to a particular run and stage. AP sees who is waiting, for how long and what to do next. The simulator separates addressable loss, growth, potential gross benefit, incremental cost and break-even improvement. Active labor requires recorded work minutes. Elapsed wait time stays separate. Only finance-verified erroneous payments and recoveries enter net realized loss. Exposure and independently supported prevention estimates appear separately. An unsupported baseline stays unknown.

Use **Case Provided**, **Assumption**, **Synthetic**, **Measured** and **Estimated** consistently. For example, measured latency on synthetic documents is valid for that test setup. It says nothing about actual annual savings.

## 7. Rollout and handoff

1. **Prove the local core.** Run the case command, test each supplied format, inspect the logs, exercise due payment, rejection, verification and recovery. Demonstrate replay only if a sanitized live trace exists.
2. **Observe in shadow.** Capture independent assessments against identical inputs. Adjudicate disagreements and sample agreements. Keep shadow data out of finance and operational decisions.
3. **Assist before expanding.** A finance owner approves eligibility criteria, tolerable errors, evidence age and escalation service levels. Launch limited automation only after safety tests pass and the customer accepts measured quality, workload and cost.
4. **Stop when a critical control fails.** Pause new automatic submissions, verify outstanding bank outcomes and require independent authorization before resuming. Configuration rollback creates a new audited version. It cannot reverse a transfer.

| Acme must supply | Prototype fallback | Consequence until supplied |
|---|---|---|
| Verified identity, delegated authority, trusted payee accounts | Synthetic identities and local payee references | No real approvals or disbursement. |
| Purchase orders, goods receipts, reliable item and price data | Inventory snapshot plus evidence-based human holds | No three-way match or assurance of contractual pricing. |
| Calendar, SLAs, sampling policy and exception authority | Visible, versioned demonstration parameters | No production schedule or automatic exception entitlement. |
| Loss breakdown, invoices with labels, rates and active handling time | Labeled scenarios and synthetic fixtures | No validated ROI claim. |
| Data processing permission and banking contract | No network by default and independent mock ledger | No live transmission of client data by default. |

**Recovery boundary** Restart uses the original key. Restoring an older backup is a different failure because a later payment ID may be absent from the snapshot. Before enabling dispatch, compare the restored records with the independent ledger, including entries created after the snapshot. Keep the workspace paused if ledger coverage is incomplete. See [F44](Galatiq-LLD.md#f44) and [F65](Galatiq-LLD.md#f65).

**Handoff** Submit one public GitHub repository link. Include a quick start, sample gallery, links to the two technical designs, a client brief, evaluation report, recovery runbook and optional recorded walkthrough. Mark each capability implemented, simulated, deferred or untested when the code exists. Keep secrets, private invoices, raw traces and internal working notes outside the repository.

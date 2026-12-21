# SettleProof

**AI-Powered Invoice Processing with Verifiable Decisions and Financial Controls**

The [Acme case brief](https://github.com/galatiq-ai/galatiq-case-invoices) reports $2 million in annual losses, a 30% error rate and five days of invoice processing delays.

SettleProof helps Acme’s accounts payable team review invoices with AI agents while deterministic rules control approval routing and simulated payments.

A [**Decision Receipt**](docs/gallery/index.md#extended) shows the evidence behind a recommendation, what changed, who approved it and whether payment settled.

*Local prototype · Synthetic demo data · Simulated AI and payments in offline mode*

## Quick Start

```bash
git clone https://github.com/liyancen0305/settle-proof.git
cd settle-proof
./start.sh
```

Use Linux or macOS with Python 3.11+, venv, pip and internet access for the first install. The demo needs no API key, official invoices, wheel bundle or Chromium installation.

Open the printed local address. The approval demo normally uses port 8330 and selects a free port if occupied. Stop with Ctrl+C. Restart to keep your work.

**Try this first.** Under **Demo user**, select **approver** and click **Switch user**. On Home, find **DEMO-AP-2500** and choose **Review & Approve** → **Decision Receipt**. Opening the review leaves the decision pending.

| Demo user | Where to look |
|---|---|
| AP · `editor` / `approver` | Upload invoices or review the $2,500 case independently. |
| VP · `vp` | Inspect the prior AP decision on DEMO-VP-15000. |
| IT · `it` | Run `./start.sh --profile payments` and open Needs intervention. |
| CFO · `cfo` | Run `./start.sh --profile history` for weekly reports and Business Simulator. |
| Auditor · `auditor` | In history, follow Audit Trail entries to earlier receipts. |

Each profile stores its own data. Preparing history can take several minutes.

## How It Works

![Invoice processing from extraction through review and approval. Holds require verification and revalidation. Only authorized payments reach the simulated bank.](docs/assets/settleproof-workflow.svg)

Follow the [corrected invoice](docs/verification.md#extended) from a $1,500 proposal to a verified $15,000 total. The scheduled receipt shows both approvals and zero debit attempts. The later receipt shows one simulated settlement.

## Key Design Decisions

Critique runs on every invoice: every approval or rejection recommendation is independently reviewed before it can take effect, including corrected amounts. Tiering decides only the approval path — an eligible Level 1 invoice can proceed automatically, but only after Critique. Human sampling is an additional AP check, never a substitute for Critique.

If an invoice is held before a recommendation exists, there is nothing to review until the hold clears. Incomplete reviews block release. See the [review rules](docs/evaluation.md#review-boundaries).

| Decision | Business consequence |
|---|---|
| Independent AI Reviewer | The reviewer checks the recommendation against its evidence and can request a correction. |
| Deterministic controls | Code calculates amounts and enforces holds. An agent cannot waive a failed check. |
| Independent authorization | Eligible L1 invoices can proceed automatically after review and controls. L2 requires AP. L3 adds an independent VP. |
| Versioned receipts | Reviewers can reconstruct a decision before settlement and check payment separately. |
| Cost controls | Budgets limit tokens, retries and spend. Receipts track inference charges separately from CFO processing estimates. Offline simulations incur no provider fees. |

## Evaluation & Results

Of 19 provided files, 9 had specified expected outcomes and passed their checks. The remaining 10 were observed without specified expected outcomes.

The [offline comparison](docs/evaluation.md) tests orchestration and controls with scripted responses. Four [live Grok runs on 2026-12-21](docs/evaluation.md#live-evaluation-2026-12-21) produced extraction outputs that the workflow checked, but no trial produced a scored approval proposal, so live decision accuracy is N/A and savings remain unmeasured.

## Documentation

| Resource | Purpose |
|---|---|
| [High-Level Design](docs/Galatiq-HLD.md) · [Low-Level Design](docs/Galatiq-LLD.md) | Original plans and priorities |
| [Evaluation Criteria Map](docs/evaluation-criteria.md) | Verify each review criterion |
| [Test case gallery](docs/gallery/index.md) | Inspect individual receipts |
| [Client guide](docs/client-brief.md) · [Metrics](docs/metrics.md) | Interpret costs and outcomes |
| [IT runbook](docs/it-runbook.md) | Investigate uncertain transfers |
| [Full Verification](docs/verification.md#offline-setup) · [Implementation notes](docs/implementation-notes.md) | Reproduce checks and trace implementation |

## Why I Built It This Way

At PwC and Amazon, I learned to ask how decisions are checked.<br>
Working on anomaly detection and advertising systems taught me to look for the supporting evidence.<br>
Running an Airbnb and a glamping business puts me on the other side of the invoice.<br>
I want to know what I owe, when to pay and whether I’ve already paid. Those questions shaped the Decision Receipt.

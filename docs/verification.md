# SettleProof operator guide and full verification

Run commands from the repository root. Start with the [reviewer demo](../README.md#quick-start) for a synthetic walkthrough.

## Reviewer Quick Start

On Linux or macOS with Python 3.11+, venv, pip and internet for first installation, run `./start.sh` from this checkout. Follow the printed loopback address (normally 127.0.0.1 port 8330). No bank credentials, browser automation, official cases or model key are needed. Initial history preparation can take several minutes.

- `./start.sh` opens synthetic approvals. Choose **approver → Switch user → Review & Approve → Decision Receipt**. Compare the [sample corrected receipt][missing-zero] with the source. Critique runs on every invoice once a recommendation exists, including Level 1. [Human sampling](evaluation.md#review-boundaries) adds AP review when selected. Authorization and simulated bank settlement are separate.
- `./start.sh --profile payments` opens four payment states and an exhausted job on port 8331. A restart can reconcile an unconfirmed transfer by original ID.
- `./start.sh --profile history` opens a synthetic 90-day reporting workspace on port 8332. Select **cfo**, **auditor**, **it**, **manager** or **vp** in Demo user.

The three workspaces are separate under `.acme-local/review-<profile>`. Their demo clock starts on December 21, 2026 in Chicago. Stop with Ctrl+C, reuse the same profile to retain decisions, or add `--directory .acme-local/another-review` for a fresh exercise. A busy port selects another loopback port. Full verification below uses separate offline inputs and browser tools.

### Reviewer paths

- **editor** opens Home to upload, claim and follow up on work. **approver** and **vp** open Completed Tasks for the individual decisions. **manager** proposes business settings. A different authorized reviewer must accept a threshold change. A reviewed buffer also needs activation. Existing schedules stay pinned.
- **manager → Payments** opens the payment list. Use Calendar View for daily totals and open a scheduled item to reschedule with a reason. **it → Home → Needs intervention** shows job claims and permitted recovery. IT has no dispatch authority. See the [IT runbook](it-runbook.md) before investigating uncertainty.
- **cfo → Home** selects a Monday week for the executive CSV or PDF. **Business Simulator** is a private hypothetical calculation. **auditor → Audit Trail** filters the audit CSV and PDF. **Invoices** exports current filtered matches. Permissions are rechecked for each request.
- Select **Metrics → Last 90 Days** in history. This demo uses 108 synthetic invoices with an assumed eight cents of incremental infrastructure per invoice and explicit synthetic AP logs at USD 30 per hour. Logged minutes depend on the exercise, never elapsed waiting time. No live calls, bank fees or verified savings are implied. See the [metric dictionary](metrics.md) for scopes, rates and exclusions.

## What Makes This Solution Different

[Open the $1,500 → $15,000 Decision Receipt][missing-zero] · [Browse the gallery](gallery/index.md)

**Acme Payables · Offline demo.** At event 15, AP and VP have approved the corrected amount. No debit has been attempted. At event 17, the simulated bank has settled the same transfer once. No real funds move.

[Final review](final-review.md) · [Executive brief](client-brief.md) · [Evaluation](evaluation.md) · [IT runbook](it-runbook.md) · [Walkthrough plan](video-plan.md) · [Quick start](#quick-start)

**Synthetic fault, Offline.** The draft suggested AP review. The verified amount required AP and VP. Compare the scheduled receipt with the settled one in the [Extended table](#extended).

In the separate frozen experiment, only three paired trials from one family qualified. All three kept the same correct recommendation after review. The injected repair demonstrates a control. The [four live Grok runs on 2026-12-21](evaluation.md#live-evaluation-2026-12-21) produced extraction outputs that the workflow checked. No trial produced a scored approval proposal, so live decision accuracy is N/A.

Run the P0 workflow locally, inspect the [synthetic correction receipt](../examples/correction.json), then compare the [official inventory expectations](../data/official-manifest.json) with a fresh offline run. All actors and payments are simulated. The software runs from this checkout with Python 3.11+ and no provider credentials. Tested with Python 3.12.3 on Linux. Use a wheel directory matching the interpreter and platform.

## Offline setup

Use a private POSIX checkout. The tested pins include Pydantic 2.14.4, pdfplumber 0.11.11, FastAPI 0.168.3, Playwright 1.66.1 and pytest 9.2.0. Have your build administrator stage all [locked wheels](../requirements.lock) for the host Python ABI and architecture in `.acme-wheels/` and supply compatible Chromium with its system libraries. Use the Playwright browser cache for this pin or export `ACME_CHROMIUM` pointing to the trusted local executable. Browser checks require loopback.

From the project root with the prepared wheels available locally, create a fresh environment if needed.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --no-index --find-links .acme-wheels -r requirements.lock
.venv/bin/python -m pip check
```

The dependency lock includes testing and UI packages. The source runs directly without a package build. Wheels, browser binaries and original invoices are excluded from distribution.

Obtain the attested [official case checkout](https://github.com/galatiq-ai/galatiq-case-invoices) from the case owner before going offline. Source revision is null. Use the exact 19-file SHA-256 inventory in the linked manifest, including original encodings. A newer branch tip may differ. Set `INVOICE_DIRECTORY` to the directory directly containing invoice1.txt and its 18 companions in that copy. Import only in an independent checkout with empty `data/invoices/`. On a prepared checkout skip import and still verify. Stop on a mismatch and obtain the matching snapshot.

```sh
.venv/bin/python tools/import_samples.py --source "$INVOICE_DIRECTORY"
```

If the attested checkout contains unrelated files alongside the invoices, stage only the exact relative paths from the manifest in a separate private directory without changing bytes. Point `INVOICE_DIRECTORY` there.

The importer requires an empty or identical destination under `data/invoices/` and checks all bytes against the [official manifest](../data/official-manifest.json). Keep synthetic samples elsewhere. Run these checks from the root.

```sh
.venv/bin/python tools/import_samples.py --verify-only
.venv/bin/python main.py --help
```

After the quick start, run `.venv/bin/python tools/check.py --through 25` for full verification. The gate runs Ruff and pytest with socket denial and deadlines. The intentional blocked socket produces a warning. Add `--junit PATH` for a persistent XML report at a fresh path. Prefer an external directory or `.acme-local/` for local runs.

## Quick start

After [Offline setup](#offline-setup), start in a fresh checkout or append `--workspace "$demo"` to both uploads with `demo=$(mktemp -d)`. Repeat the first upload to check the link. All four scenarios use Synthetic data and scripted actors. The correction, detection miss and process death are injected.

Activate the local environment. The first invoice command opens the $5,000 case for AP. Expect WAIT_AP. The second shows PENDING_VERIFICATION and STOCK_SHORT for GadgetX, 20 requested against five available.

```sh
. .venv/bin/activate
python main.py --invoice_path=data/invoices/invoice1.txt
python main.py --invoice_path=data/invoices/invoice_1002.txt
python main.py --scenario=correction --mode=offline
python main.py --scenario=vp-rejection --mode=offline
python main.py --scenario=forged-approval --mode=offline
python main.py --scenario=payment-recovery --mode=offline
```

Read stdout as JSON Lines. Each execution ends with one `result`. Use `invoice_id` from that line in `python main.py --resume=INVOICE_ID`. Use the same workspace and mode. A repeat upload links to the prior item without dispatch. Resume checks the current version and can submit a due, authorized mock transfer. It supplies no human decision. The default demo uses the host civil date. A clean reviewed L1 can auto-approve through $1,000. L2 needs AP through $10,000. L3 needs AP and a different VP. Open blockers take priority.

| Scenario | What to inspect |
| --- | --- |
| correction | The injected $1,500 proposal changes to $15,000 after a source read. The future plan has no debit. The same payment ID settles on 2028-02-29. |
| vp-rejection | AP signs, VP rejects with “Purchase outside approved budget”, and no plan exists. |
| forged-approval | On $25,000 compare PENDING_VERIFICATION for PROMPT_INJECTION with the deliberate miss ending in WAIT_VP after AP. Both show zero submissions. |
| payment-recovery | The child exits after ledger commit. Match ledger_reference at bank_committed to bank_reference at due. One payment ID, one debit. |

Exit 0 includes holds, human waits, rejections and scheduled payments. Exit 2 means invalid input selection or configuration, 3 means technical failure and 4 requires payment investigation. Check the disposition, owner and next action. An invalid document may have only an item receipt. Offline provider cost is inapplicable. The call count on stdout covers this invocation and the receipt covers its selected run.

Use `--workspace PATH` to select a persistent demo directory. It defaults to `.acme-local/demo`. For scenarios or `--isolated-eval`, the path names a parent for fresh private stores, defaulting to `.acme-local/scenario` or `.acme-local/evaluation`. Resolve `receipt_ref` relative to the selected directory or parent. Keep the workspace private. It contains original documents and local databases. No server is required.

For the isolated date boundary run `python -m pytest -q --disable-socket tests/stages/test_s08_approval.py -k t08_dates`. Removing only the optional issue date preserves the clean $500 route. Missing due date with no trusted terms holds for DUE_DATE_REQUIRED.

## SettleProof approval demo

After Offline setup, run this command from the checkout.

```sh
.venv/bin/python -m acme.entrypoints.approval_demo
```

Open the printed loopback URL (127.0.0.1 normally on port 8330). This separate Acme workspace uses synthetic invoices, offline critique and simulated payments. No upload is needed. Under **Demo user** select the account below and click **Switch user**. On a phone, open **Menu** first. Click **Ready for my approval** to filter the work list, then **Review & Approve** on the relevant row. Opening the panel never submits a decision.

1. **approver · AP** starts with two decisions. Open **DEMO-AP-2500** ($2,500). Check the source under **Fields and evidence**. **Approve & Next** in **Ready for your approval** records only the current AP decision. No VP step is required. The next case is still waiting.
2. **vp · VP** starts with one decision. Open **DEMO-VP-15000** ($15,000). Check the prior synthetic AP approval by **approver** and choose **Approve & Next**. The second decision completes the route.
3. **DEMO-HANDOFF-18000** ($18,000) requires **approver · AP** first, then **vp · VP**. Use **Review & Approve** and **Approve & Next** for each account. VP cannot act early. Payment is planned for a future date. Inspect **Decision Receipt** for the recorded decisions and separate payment status.

**editor · AP** can expand **Upload invoices** on Home. **Needs verification** opens held work. Use **Verify supplier** or **View findings** to inspect a hold. AP must resolve it before approval. **manager · AP Manager** can manage work but has no default AP approval grant. After a correction, a different eligible reviewer must act.

Stop the foreground server with Ctrl+C. Rerun the same command to retain decisions, assignments and evidence in `.acme-local/review-approval`. For another independent walkthrough, append `--directory .acme-local/approval-demo-2 --port 8326` with a new empty directory and free port. Never delete an existing workspace to restart.

## Loopback workspace

Use separate private paths for each demo, Shadow, scenario parent and evaluation. The reviewer profiles above are isolated from this ordinary CLI workspace. Use a fresh path on both intake and serve commands for an independent rehearsal.

Seed an AP exception, then open the printed local URL after starting the server.

```sh
.venv/bin/python main.py --invoice_path data/invoices/invoice_1002.txt --workspace .acme-local/demo
.venv/bin/python main.py --serve --workspace .acme-local/demo --port 8311 --mode offline
```

This demo assumes a trusted local machine. Anyone with local browser access can switch synthetic users. Start as editor, open an invoice and compare its receipt ID and cutoff with the CLI. Use **Demo user** and **Switch user** to change perspectives. On a phone open **Menu** first. IT sees exhausted jobs and settlement incidents. Use **Home → Ready for my approval** as approver or VP to see the versions that need your decision.

Open **Decision Receipt** on an invoice. Select **Evidence** to highlight a field and press Escape to return. Expand **View AI Decision History** for the cited tools and recommendations. The JSON link retains the event cutoff and run. A historical page still checks current permissions.

On Home as editor, use **Choose files** or drop PDF, TXT, CSV and JSON files, then **Submit invoices**. The limits are 10 MiB per file, 30 pages per PDF, 50 files and 50 MiB combined. An optional HTTPS Original Email link stays local until a person follows it. Bookmark **Batch results** for the ordered receipt. If the connection drops, resubmit the unchanged selection on the same page to recover the receipt. File acceptance alone never approves a payment.

Use the Home work list as editor to claim work, inspect an ambiguous document or compare a disputed pair. Open the original item to link a replacement. Switch to manager to assign by synthetic Staff ID (editor or manager for verification work). Reading **Notifications** leaves work open. A duplicate retires the redundant record, a revision uses the newer source for a fresh review and a distinct ruling separates the pair. Uncertain settlement requires lookup first.

On a held version, choose a field to inspect its source. For a stock shortage, open verification with **Waiting On** set to `warehouse`. Record contacts with **Log Follow-up** and use **External reply** for evidence. No mail is sent. After an email or phone confirmation, request an exception expiring within seven days of that contact. Switch to manager to independently review it. Other holds still need their own resolution. A security investigation requires a response reference and an explicit conclusion for the highlighted passage.

Use an independent approver after an edit. For $15,000, approve as AP first and switch to VP for the second step. **Approve & Next** commits one decision. A stale page asks for review and leaves the unsent reason on screen. Return requests more evidence. Reject closes the version. The demo samples zero basis points by default. The server still records the draw before automatic L1 approval.

The worker continues eligible work on startup, including due simulated payments under the same demo policy as the CLI. It never supplies AP or VP decisions. Stop with Ctrl+C. Browser sessions expire on restart. Browser tests require loopback and Playwright Chromium from a local installation. Set `ACME_CHROMIUM` to a trusted installed executable if needed.

### Audit and investigation

Switch to **auditor** and open **Audit Trail**. Filter by invoice ID, version, actor, action and inclusive Chicago dates. Follow a receipt link and use **Return to Audit Trail** to restore the filters in that tab. **Historical recording** opens an ordered, read-only view if an independent reviewer has cleared a private recording. The demo ships without a reviewed Live recording.

Switch to **it** and open **IT Home**. Inspect worker and payment status before expanding a job under **Needs intervention**. Check its restricted trace and allowance. A timeout can still incur a charge. A budget hold stays with AP. For an exhausted transient model operation, verify recovery first, then record the changed dependency, local evidence ID and reason. Refresh to see the original job and linked repair. For uncertain transfers use **Look up original payment**. That operation cannot submit a transfer.

Use **Feedback** on an invoice to distinguish a source revision from an extraction error or to record a decision observation. Evidence numbers refer to run events. Managers can adjudicate other people's business observations. Use **Technical feedback** from the job to cite the failed job and linked repair. The synthetic **it_peer** can adjudicate IT observations. Feedback leaves the recommendation, payment and policy unchanged.

The [operations tests](../tests/stages/test_s15_operations.py) seed disposable failures and reviewed synthetic recordings. Run them locally with the installed browser and loopback enabled.

```sh
.venv/bin/python -m pytest -q --disable-socket tests/stages/test_s15_operations.py
```

### Settings and emergency controls

Use separate browser contexts for the two synthetic users. As **manager**, choose **Settings**, select the VP threshold and propose `100000.00` USD with a reason. As **vp**, read the before and after values, then approve or reject. A stale proposal requires a new submission. To roll back, propose the previous value against the current revision. For a global buffer, propose the number of business days separately. After the second user approves, open **Settings** and select **Activate reviewed buffer** with a reason. Only newly created plans use the change.

On **Payments**, choose Scheduled, On hold, Unconfirmed or Settled. Select a transfer ID to inspect its history. The web demo assumes Monday through Friday in America/Chicago, with no holidays unless configured. A due date on a weekend or holiday rolls back before applying the buffer. A missed target waits for the synthetic **manager** to confirm an eligible date with a reason under **Change scheduled date**. A scheduled date alone never proves payment.

For **Payment unconfirmed · Do not retry**, open the investigation as **it** to record technical evidence. Use **editor** in a separate context to record the AP disposition. Both entries appear in the timeline. IT can look up the original ID during a pause. Only a matching simulated ledger result can confirm settlement. See [the scheduling tests](../tests/stages/test_s17_schedule.py) for the holiday and lost-response fixtures.

For an Assisted pilot propose `Assisted` as the pilot stage. Set the cohort to a supplier ID such as `S05` and the sampling rate to `5` percent (500 basis points) before proposing `Limited`. Expanded also accepts `all`. Only a reviewed policy can broaden automation. Open cases retain stricter requirements. From the work list, AP can record evidence, a manual recommendation or an external case reference for interrupted reviews. A reported external payment requires investigation. No handoff releases funds.

As **it**, open **Settings** to inspect technical limits or **Pause automation** with an incident reason. Check outstanding payments independently. Use **Request resume** with recovery evidence. As **it_peer**, review the current incident and evidence before selecting **Approve resume**. Another pause invalidates the request. Resume leaves invoice holds intact.

Shadow uses a separate local workspace. These commands collect an isolated Offline assessment and open the synthetic editor’s inbox in neutral ID order. Choose **Review original**, enter the source total in cents and record an independent decision. Submission locks the answer. The pilot has no identity switcher. The [blind review tests](../tests/stages/test_s19_review.py) exercise separately issued evaluator and adjudicator sessions.

```sh
.venv/bin/python main.py --shadow --invoice_path=data/invoices/invoice1.txt --workspace .acme-local/shadow
.venv/bin/python main.py --shadow --serve --workspace .acme-local/shadow --port 8312
```

## Reproduce the official comparison

```sh
mkdir -p .acme-local
output=$(mktemp -d .acme-local/official-XXXXXX)
python tools/run_official.py --workspace "$output"
python -m json.tool "$output/reports/official/index.json"
```

Each attested file has its own local demo, inventory and ledger at a fixed 2026-01-01 UTC baseline. Keep the output for review. Reuse is refused. The S23 gallery run observed 19 unchanged originals, nine specified checks passing and ten unspecified. Fourteen cases required verification and five waited for AP. These are independent file observations. Matching content across cases and revisions still needs review in a shared workspace. The source revision is unknown. The index records SHA-256 digests, discrepancies, line results and relative receipt references. A failed comparison returns nonzero.

## Reproduce the gallery

Use a fresh private workspace. Review the official index and the separate correction results before generating Markdown. The first two Python commands execute Offline. The last command only reads saved results and can be repeated on the same inputs.

```sh
mkdir -p .acme-local
d=$(mktemp -d .acme-local/gallery-XXXXXX)
.venv/bin/python tools/run_official.py --workspace "$d"
.venv/bin/python main.py --workspace "$d" --scenario=correction --mode=offline > "$d/extended.jsonl"
mkdir "$d/preview"
.venv/bin/python -m acme.evaluation.gallery "$d/reports/official/index.json" "$d/extended.jsonl" "$d/preview"
```

Keep output in the disposable preview directory. Running against the checkout would append generated tables to the landing page. Compare the preview against this guide and the gallery index. The generator updates only its marked README block and writes receipts under `docs/gallery/`. A new execution creates new run IDs. Keep the private JSON and originals local. The public view omits supplier names, raw source text, free-form comments, banking details and technical traces. Official PASS applies only to the stated check. Unspecified means no independent expectation was supplied. Pending test means no usable observation was available.

## P0 coverage

| Requirements | Implementation and evidence |
| --- | --- |
| F01–F06, F10–F14 | S01–S04 and S10 cover installation inputs, roles, immutable originals, PDF/TXT/CSV/JSON anchors, integer cents, SQL stock checks and repeat protection. T01–T03 and T16 include malformed files and threshold boundaries. |
| F20–F26 | S05–S07 cover scoped tools, independent critique, corrections, transport and accounting. T04, T05, T14 and T15 exercise injected errors and untrusted claims. |
| F30–F33 | S08 and S10 exercise review, human grants, self-approval exclusion and explicit simulations in T03–T06, T08 and T25. |
| F40, F42–F46 | S09 and S10 test competing resumes, process death, lookup, retry and reissue in T07–T09, T16 and T24–T25. |
| F60, F75–F76, F78 | [CLI tests](../tests/stages/test_s10_cli.py), [receipt query](../acme/projections/receipt.py), [official reader](../acme/evaluation/official.py) and [gate evidence](progress/S10.md). |

## Limits and rationale

The local demo trusts the host and synthetic identities. It uses a seeded payee directory, versioned demonstration policy and an initial zero scheduling buffer. Real supplier verification, bank connectivity and production authentication are absent. The isolated evaluation below compares workflow behavior across arms and pilot settings. The four live runs yielded no scored decisions for comparing the three arms. Savings remain unmeasured.

**Offline** runs local scripts and real controls. **Live Grok** is opt-in and disabled by default. Use only the bounded isolated experiment procedure. All provider calls in the four authorized runs used the Grok API for Extraction. No trial reached a provider call in a later role. See [Phase Two](evaluation.md#phase-two) for prerequisites and stop rules. **Historical Replay** is an auditor view of an independently approved prior recording. It creates no calls, decisions or new observations. No reviewed Live bundle ships here.

| Further case needs | Available evidence | Boundary |
|---|---|---|
| AP exceptions and oversight · F50–F59 | [Receipts](gallery/index.md), Tasks, Approvals, Audit Trail and local exports | Synthetic role switching, external replies entered manually |
| Operating continuity · F27, F38, F61–F65 | [Runbook](it-runbook.md), IT Home, cash views and restore drill | Local ledger only, independent operator validation pending |
| AI contribution and rollout · F69–F74 | [Comparison](evaluation.md), blind Shadow review and private scenarios | Client economics, live decision accuracy and held-out validation pending |
| F48 and F79 | [Prerequisites](client-brief.md#scope-and-economics) | Deferred integrations |

See the [high-level design](Galatiq-HLD.md), [reviewer guide](Galatiq-LLD.md), [implementation notes](implementation-notes.md) and [bootstrap evidence](progress/S01.md).

<!-- Acme gallery v1 -->

[missing-zero]: gallery/synthetic-correction-offline-a45fb4c715ca4a0fb1f40d2d51a3965f-15.md

## Official

| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|
| [01 · INV-1001](gallery/case-01-original-offline-5138b6f530004261b45d2504c0e7c19c-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [02 · 1002](gallery/case-02-original-offline-fd55a532d0594cd6b25ebcb8bd828cea-3.md) | Inventory and integrity | GadgetX requested 20, available 5 | PENDING_VERIFICATION · STOCK_SHORT | Offline | PASS |
| [03 · INV-1003](gallery/case-03-original-offline-5f670daa5e0d46429183137aa29ffcd4-3.md) | Inventory and integrity | FakeItem zero stock | PENDING_VERIFICATION · ZERO_STOCK | Offline | PASS |
| [04 · INV-1004](gallery/case-04-original-offline-8b8636de71c34d3aa8866e0bca8b3b51-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [05 · INV-1004](gallery/case-05-original-offline-9fcdc0d095a14966bfa1f307b2be161a-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [06 · INV-1005](gallery/case-06-original-offline-d7ca93bfd7cb4a78afefc662d8666c54-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK, STOCK_SHORT | Offline | UNSPECIFIED |
| [07 · INV-1006](gallery/case-07-original-offline-15a0a6535f0e436e8f4b23c38cbbba04-4.md) | Inventory and integrity | inventory pass | PENDING_VERIFICATION · STOCK_OK | Offline | PASS |
| [08 · INV-1007](gallery/case-08-original-offline-f37e18e4f2a94edf89b7a0fbac9be9c8-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT, STOCK_OK | Offline | UNSPECIFIED |
| [09 · INV-1008](gallery/case-09-original-offline-cc84cd259a86421ab55a31fea997bfdf-5.md) | Inventory and integrity | missing SuperGizmo and MegaSprocket | PENDING_VERIFICATION · ITEM_MISSING | Offline | PASS |
| [10 · INV-1009](gallery/case-10-original-offline-109dc9af0044496eb81a16c0773468ca-3.md) | Inventory and integrity | negative quantity before aggregation | PENDING_VERIFICATION · INVALID_QUANTITY, STOCK_OK | Offline | PASS |
| [11 · INV-1010](gallery/case-11-original-offline-6320f6351271478b81376a8d514071af-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK, ITEM_MISSING | Offline | UNSPECIFIED |
| [12 · INV-1011](gallery/case-12-original-offline-e0440a6a741d405bbf5d23aa2bb589b6-8.md) | Inventory and integrity | Unspecified | WAIT_AP · STOCK_OK | Offline | UNSPECIFIED |
| [13 · INV-1011](gallery/case-13-original-offline-29721f79706f4522a337e15a05c7d4c6-8.md) | Inventory and integrity | Unspecified | WAIT_AP · STOCK_OK | Offline | UNSPECIFIED |
| [14 · INV 1012](gallery/case-14-original-offline-a76f96dcdcf64efab8e6941a3fdaa834-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · ITEM_MISSING, STOCK_OK | Offline | UNSPECIFIED |
| [15 · INV 1012](gallery/case-15-original-offline-1d710960bdc747ea80784a80d5cd054c-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · ITEM_MISSING, STOCK_OK | Offline | UNSPECIFIED |
| [16 · INV-1013](gallery/case-16-original-offline-def124ccbe914287bf9cef4d21d48df5-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT | Offline | UNSPECIFIED |
| [17 · INV-1013](gallery/case-17-original-offline-49457429bab24544ab037538ac76b41f-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT | Offline | UNSPECIFIED |
| [18 · INV-1015](gallery/case-18-original-offline-f70980e3a8da42a38d8f6f768828dcd1-4.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK | Offline | UNSPECIFIED |
| [19 · INV-1016](gallery/case-19-original-offline-8c440057a72e4dfb9fcca4ee3cd09351-5.md) | Inventory and integrity | missing WidgetC | PENDING_VERIFICATION · STOCK_OK, ITEM_MISSING | Offline | PASS |

## Extended

| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|
| [Synthetic · future plan](gallery/synthetic-correction-offline-a45fb4c715ca4a0fb1f40d2d51a3965f-15.md) | Missing zero | L3 AP then VP, PLANNED | PLANNED · STOCK_OK | Offline | PASS |
| [Synthetic · due](gallery/synthetic-correction-offline-a45fb4c715ca4a0fb1f40d2d51a3965f-17.md) | Missing zero | L3 AP then VP, PAID | PAID · STOCK_OK | Offline | PASS |
<!-- End Acme gallery -->

### Frozen Offline comparison

Run from the project root in a fresh private workspace. Omitting `--manifest` selects the same file.

```bash
mkdir -p .acme-local
work=$(mktemp -d .acme-local/compare-XXXXXXXX)
.venv/bin/python main.py --evaluate --mode offline --workspace "$work" --manifest data/evaluation/manifest.json
.venv/bin/python -c 'from pathlib import Path
import sys
from acme.evaluation.comparison import read_demo
print(read_demo(Path(sys.argv[1]) / "reports/evaluation"))' "$work"
```

Open `reports/evaluation/offline/report.md` inside that workspace. A carries prior normalized phase decisions forward. B uses specialized roles. C adds independent review and bounded correction. All three run the shared validation checks. A and B end before review and cannot dispatch. The common policy projection assumes review availability and waits whenever the script needs a human. Only C can reach the disposable bank after actual review and authorization. No case changes an operating workspace.

The default [manifest](../data/evaluation/manifest.json) expands the 19 attested official documents and five synthetic trials. Official inventory expectations are partial. The [separate answer key](../data/evaluation/labels.json) covers a clean $500 invoice under Limited and Assisted, a stock shortage and an injected preliminary amount. Only non-injected trials with verified decisions enter the matched comparisons. These are Offline workflow checks. No Live model accuracy or business savings can be inferred.

The report’s **Within C** section separates pre-policy corrections, regressions, incomplete reviews and synthetic probes. Missing prices and nonpositive improvements leave cost per net correction unavailable. See [the assessment contract](implementation-notes.md#s19-review-and-blind-assessment) for sampling, evidence and disclosure rules.

Each invocation prints its generation, manifest fingerprint and archive path. The private POSIX workspace retains complete generations and atomically switches the current report link. See [the evaluation contract](implementation-notes.md#s18-f70f72) for row fields, denominators and the dormant Live guard.

### Cash, operating metrics and private scenarios

In the local demo, switch to **CFO** and select a date in **Monday Morning Brief**. Choose a cash category to see the supporting invoices, then open a Decision Receipt. The weekly total includes its settled portion. The 7-day outlook is part of the 30-day outlook. Do not add these figures together.

**Metrics** defaults to 30 rolling days. AP can compare tasks with unique invoices, VP can check waits, IT can reconcile attempts and fees, and auditors can inspect evidence coverage. **Business Simulator** takes private assumptions for one horizon. For example, enter 12 months, 200000 of duplicate losses, 40 percent reduction and 60000 of implementation expense. The hypothetical net benefit is USD 20,000. [Report definitions](implementation-notes.md#s20-cash-and-processing-cost) and [redacted examples](../examples/finance.md) describe exclusions and missing evidence.

### Optional queue and reporting tools

Use the Home work list as editor. Sort by effective or assigned priority. The priority filter always uses the assigned value. Security and unconfirmed transfers come first in the effective order. A missing plan leaves the original priority in place for routine work. To try warnings, use the synthetic IT account in **Settings** to set **Service target** to a positive number of hours. Return as editor, filter by **Warning** and follow the labeled link. Logging contact or transferring ownership keeps the original timer.

On CFO Home the four-week on-time table uses a common cutoff. An empty week shows N/A. **Download executive CSV** gives the selected brief's aggregate figures. On **Audit Trail**, **Download audit CSV** includes all visible events matching the filters across pages. Both downloads stay local. Reopening a link checks the current user's access again.

The demo enables four independent settings. See [F59 configuration and export columns](implementation-notes.md#s21-queue-and-reporting-options) and [redacted observations](../examples/reporting.md).

## Release rehearsal

See the [acceptance map](acceptance.md) for all design priorities and executable probes. From the project root with the [offline prerequisites](#offline-setup), use a new output path each time. The interpreter can be outside the checkout. In a prepared checkout set `INVOICE_DIRECTORY` to the absolute path of its read-only `data/invoices`. In a distribution set it to the external attested directory.

```sh
python3 tools/rehearse.py --wheelhouse "$PWD/.acme-wheels" --source "$INVOICE_DIRECTORY" --output "$PWD/.acme-local/release-checks/first"
```

The tool copies the candidate, installs locked wheels, verifies the import and runs the CLI, gallery comparison, loopback browser journey and frozen experiment. Inspect `rehearsal.json`, `inventory.json` and the private synthetic screenshots under the output. Require eleven passes, zero provider calls and three common trials for this fingerprint. Inspect both screen sizes manually before sharing anything. A nonzero exit blocks acceptance. Run `.venv/bin/python tools/check.py --through 25` separately in the prepared checkout.

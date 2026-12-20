# Acme Payables

[Open the $1,500 → $15,000 Decision Receipt][missing-zero] · [Browse the gallery](docs/gallery/index.md)

The synthetic draft suggested AP review. The verified amount required AP and VP. Compare the scheduled receipt with the settled one in the [Extended table](#extended).

Run the P0 workflow locally, inspect the [synthetic correction receipt](examples/correction.json), then compare the [official inventory expectations](data/official-manifest.json) with a fresh offline run. All actors and payments are simulated. The software runs from this checkout with Python 3.11+ and no provider credentials. Tested with Python 3.12.3 on Linux. Use a wheel directory matching the interpreter and platform.

## Offline setup

From the project root with the prepared wheels available locally, create a fresh environment if needed.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --no-index --find-links .acme-wheels -r requirements.lock
.venv/bin/python -m pip check
```

The dependency lock includes testing and UI packages. The source runs directly without a package build. Wheels, browser binaries and original invoices are excluded from distribution.

For an independent checkout, point the importer at the directory containing the official originals, including invoice1.txt. Skip this step on a prepared checkout.

```sh
.venv/bin/python tools/import_samples.py --source "$INVOICE_DIRECTORY"
```

The importer requires an empty or identical destination under `data/invoices/` and checks all bytes against the [official manifest](data/official-manifest.json). Keep synthetic samples elsewhere. Run these checks from the root.

```sh
.venv/bin/python tools/import_samples.py --verify-only
.venv/bin/python main.py --help
.venv/bin/python tools/check.py --through 16
```

The gate runs Ruff and pytest with socket denial and deadlines. The intentional blocked socket produces a warning. Add `--junit PATH` for a persistent XML report at a fresh path. Prefer an external directory or `.acme-local/` for local runs.

## Loopback workspace

Seed an AP exception, then open [Acme Payables](http://127.0.0.1:8311/) after starting the server.

```sh
.venv/bin/python main.py --invoice_path data/invoices/invoice_1002.txt --workspace .acme-local/demo
.venv/bin/python main.py --serve --workspace .acme-local/demo --port 8311 --mode offline
```

This demo assumes a trusted local machine. Anyone with local browser access can switch synthetic users. Start as editor, open an invoice and compare its receipt ID and cutoff with the CLI. Use **Demo user** and **Switch user** to change perspectives. On a phone open **Menu** first. IT sees exhausted jobs and settlement incidents. Use **Approvals** as approver or VP to see the versions that need your decision.

Open **Decision Receipt** on an invoice. Select **Evidence** to highlight a field and press Escape to return. Expand **View AI Decision History** for the cited tools and recommendations. The JSON link retains the event cutoff and run. A historical page still checks current permissions.

On Home or Invoices, use **Choose files** or drop PDF, TXT, CSV and JSON files, then **Submit invoices**. The limits are 10 MiB per file, 30 pages per PDF, 50 files and 50 MiB combined. An optional HTTPS Original Email link stays local until a person follows it. Bookmark **Batch results** for the ordered receipt. If the connection drops, resubmit the unchanged selection on the same page to recover the receipt. File acceptance alone never approves a payment.

Open **Tasks** as editor to claim work, inspect an ambiguous document or compare a disputed pair. Open the original item to link a replacement. Switch to manager to assign by synthetic Staff ID (editor or manager for verification work). Reading **Notifications** leaves work open. A duplicate retires the redundant record, a revision uses the newer source for a fresh review and a distinct ruling separates the pair. Uncertain settlement requires lookup first.

On a held version, choose a field to inspect its source. For a stock shortage, open verification with **Waiting On** set to `warehouse`. Record contacts with **Log Follow-up** and use **External reply** for evidence. No mail is sent. After an email or phone confirmation, request an exception expiring within seven days of that contact. Switch to manager to independently review it. Other holds still need their own resolution. A security investigation requires a response reference and an explicit conclusion for the highlighted passage.

Use an independent approver after an edit. For $15,000, approve as AP first and switch to VP for the second step. **Approve & Next** commits one decision. A stale page asks for review and leaves the unsent reason on screen. Return requests more evidence. Reject closes the version. The demo samples zero basis points by default. The server still records the draw before automatic L1 approval.

The worker continues eligible work on startup, including due simulated payments under the same demo policy as the CLI. It never supplies AP or VP decisions. Stop with Ctrl+C. Browser sessions expire on restart. Browser tests require loopback and Playwright Chromium from a local installation. Set `ACME_CHROMIUM` to a trusted installed executable if needed.

### Audit and investigation

Switch to **auditor** and open **Audit Trail**. Filter by invoice ID, version, actor, action and inclusive UTC dates. Follow a receipt link and use **Return to Audit Trail** to restore the filters in that tab. **Historical recording** opens an ordered, read-only view if an independent reviewer has cleared a private recording. The demo ships without a reviewed Live recording.

Switch to **it** and open **IT Home**. Inspect worker and payment status before expanding a job under **Needs intervention**. Check its restricted trace and allowance. A timeout can still incur a charge. A budget hold stays with AP. For an exhausted transient model operation, verify recovery first, then record the changed dependency, local evidence ID and reason. Refresh to see the original job and linked repair. For uncertain transfers use **Look up original payment**. That operation cannot submit a transfer.

Use **Feedback** on an invoice to distinguish a source revision from an extraction error or to record a decision observation. Evidence numbers refer to run events. Managers can adjudicate other people's business observations. Use **Technical feedback** from the job to cite the failed job and linked repair. The synthetic **it_peer** can adjudicate IT observations. Feedback leaves the recommendation, payment and policy unchanged.

The [operations tests](tests/stages/test_s15_operations.py) seed disposable failures and reviewed synthetic recordings. Run them locally with the installed browser and loopback enabled.

```sh
.venv/bin/python -m pytest -q --disable-socket tests/stages/test_s15_operations.py
```

### Settings and emergency controls

Use separate browser contexts for the two synthetic users. As **manager**, choose **Settings**, select the VP threshold and propose `10000000` USD cents with a reason. As **vp**, read the before and after values, then approve or reject. A stale proposal requires a new submission. To roll back, propose the previous value against the current revision. For a global buffer, propose the number of business days separately. After the second user approves, open **Settings** and select **Activate reviewed buffer** with a reason. Only newly created plans use the change.

On **Payments**, choose Scheduled, On hold, Unconfirmed or Settled. Select a transfer ID to inspect its history. The web demo assumes Monday through Friday in America/Chicago, with no holidays unless configured. A due date on a weekend or holiday rolls back before applying the buffer. A missed target waits for the synthetic **manager** to confirm an eligible date with a reason under **Change scheduled date**. A scheduled date alone never proves payment.

For **Payment unconfirmed · Do not retry**, open the investigation as **it** to record technical evidence. Use **editor** in a separate context to record the AP disposition. Both entries appear in the timeline. IT can look up the original ID during a pause. Only a matching simulated ledger result can confirm settlement. See [the scheduling tests](tests/stages/test_s17_schedule.py) for the holiday and lost-response fixtures.

For an Assisted pilot propose `Assisted` as the pilot stage. Set the cohort to a supplier ID such as `S05` and the sampling rate to `500` basis points before proposing `Limited`. Expanded also accepts `all`. Only a reviewed policy can broaden automation. Open cases retain stricter requirements. On **Tasks**, AP can record evidence, a manual recommendation or an external case reference for interrupted reviews. A reported external payment requires investigation. No handoff releases funds.

As **it**, open **Settings** to inspect technical limits or **Pause automation** with an incident reason. Check outstanding payments independently. Use **Request resume** with recovery evidence. As **it_peer**, review the current incident and evidence before selecting **Approve resume**. Another pause invalidates the request. Resume leaves invoice holds intact.

Shadow uses a separate local workspace. These commands collect an isolated Offline assessment and open the synthetic editor’s inbox in neutral ID order. Choose **Review original**, enter the source total in cents and record an independent decision. Submission locks the answer. The pilot has no identity switcher. The [blind review tests](tests/stages/test_s19_review.py) exercise separately issued evaluator and adjudicator sessions.

```sh
.venv/bin/python main.py --shadow --invoice_path=data/invoices/invoice1.txt --workspace .acme-local/shadow
.venv/bin/python main.py --shadow --serve --workspace .acme-local/shadow --port 8312
```

## Quick start

Activate the local environment. The first command opens the $5,000 case for AP. The second shows the GadgetX shortage and a verification hold.

```sh
. .venv/bin/activate
python main.py --invoice_path=data/invoices/invoice1.txt
python main.py --invoice_path=data/invoices/invoice_1002.txt
python main.py --scenario=correction --mode=offline
python main.py --scenario=vp-rejection --mode=offline
python main.py --scenario=forged-approval --mode=offline
python main.py --scenario=payment-recovery --mode=offline
```

Read stdout as JSON Lines. Each execution ends with one `result`. Use `invoice_id` from that line in `python main.py --resume=INVOICE_ID`. Use the same workspace and mode. A repeat upload links to the prior item. Resume checks the current version and can submit a due, authorized mock transfer. It supplies no human decision. The default demo uses the host civil date. A clean reviewed L1 can auto-approve through $1,000. L2 needs AP through $10,000. L3 needs AP and a different VP. Open blockers take priority.

| Scenario | What to inspect |
| --- | --- |
| correction | The injected $1,500 proposal changes to $15,000 after a source read. The future plan has no debit. The same payment ID settles on 2028-02-29. |
| vp-rejection | AP signs, VP rejects for a budget reason, and no plan exists. |
| forged-approval | Compare the detected security hold with the deliberate miss ending in WAIT_VP. Both show zero submissions. |
| payment-recovery | The child exits after ledger commit. Compare the reference at bank_committed with the lookup after restart. |

Exit 0 includes holds, human waits, rejections and scheduled payments. Exit 2 means invalid input selection or configuration, 3 means technical failure and 4 requires payment investigation. Check the disposition, owner and next action. An invalid document may have only an item receipt. Offline provider cost is inapplicable. The call count on stdout covers this invocation and the receipt covers its selected run.

Use `--workspace PATH` to select a persistent demo directory. It defaults to `.acme-local/demo`. For scenarios or `--isolated-eval`, the path names a parent for fresh private stores, defaulting to `.acme-local/scenario` or `.acme-local/evaluation`. Resolve `receipt_ref` relative to the selected directory or parent. Keep the workspace private. It contains original documents and local databases. No server is required.

## Reproduce the official comparison

```sh
mkdir -p .acme-local
output=$(mktemp -d .acme-local/official-XXXXXX)
python tools/run_official.py --workspace "$output"
python -m json.tool "$output/reports/official/index.json"
```

Each attested file has its own local demo, inventory and ledger at a fixed 2026-01-01 UTC baseline. Keep the output for review. Reuse is refused. The S10 run observed 19 unchanged originals, nine specified checks passing and ten unspecified. Fourteen cases required verification and five waited for AP. These are independent file observations. Matching content across cases and revisions still needs review in a shared workspace. The source revision is unknown. The index records SHA-256 digests, discrepancies, line results and relative receipt references. A failed comparison returns nonzero.

## Reproduce the gallery

Use a fresh private workspace. Review the official index and the separate correction results before generating Markdown. The first two Python commands execute Offline. The last command only reads saved results and can be repeated on the same inputs.

```sh
mkdir -p .acme-local
d=$(mktemp -d .acme-local/gallery-XXXXXX)
.venv/bin/python tools/run_official.py --workspace "$d"
.venv/bin/python main.py --workspace "$d" --scenario=correction --mode=offline > "$d/extended.jsonl"
.venv/bin/python -m acme.evaluation.gallery "$d/reports/official/index.json" "$d/extended.jsonl" .
```

Use a disposable output directory in place of the final dot to preview the tables. The generator updates only its marked README block and writes receipts under `docs/gallery/`. A new execution creates new run IDs. Keep the private JSON and originals local. The public view omits supplier names, raw source text, free-form comments, banking details and technical traces. Official PASS applies only to the stated check. Unspecified means no independent expectation was supplied. Pending test means no usable observation was available.

## P0 coverage

| Requirements | Implementation and evidence |
| --- | --- |
| F01–F06, F10–F14 | S01–S04 and S10 cover installation inputs, roles, immutable originals, PDF/TXT/CSV/JSON anchors, integer cents, SQL stock checks and repeat protection. T01–T03 and T16 include malformed files and threshold boundaries. |
| F20–F26 | S05–S07 cover scoped tools, independent critique, corrections, transport and accounting. T04, T05, T14 and T15 exercise injected errors and untrusted claims. |
| F30–F33 | S08 and S10 exercise review, human grants, self-approval exclusion and explicit simulations in T03–T06, T08 and T25. |
| F40, F42–F46 | S09 and S10 test competing resumes, process death, lookup, retry and reissue in T07–T09, T16 and T24–T25. |
| F60, F75–F76, F78 | [CLI tests](tests/stages/test_s10_cli.py), [receipt query](acme/projections/receipt.py), [official reader](acme/evaluation/official.py) and [gate evidence](docs/progress/S10.md). |

## Limits and rationale

The local demo trusts the host and synthetic identities. It uses a seeded payee directory, versioned demonstration policy and an initial zero scheduling buffer. Real supplier verification, bank connectivity and production authentication are absent. The isolated evaluation below compares workflow behavior across arms and pilot settings. No Live experiment, model-quality comparison or savings measurement is claimed.

For authorized Live testing only, the dormant adapter requires server-side `ACME_ENABLE_LIVE=1`, `GROK_MODEL`, `XAI_API_KEY` and `ACME_LIVE_SHA256` matching the approved file. The opt-in command is `python main.py --invoice_path=data/invoices/invoice1.txt --mode=live --isolated-eval`. A real transport has no verified upper bound in this build. Enforcement stops it with BUDGET_HOLD before transmission. No credential is needed for the demo. Never put credentials in arguments. Only an injected HTTP transport was tested. Offline evaluation uses `--mode=offline --isolated-eval` and cannot dispatch.

I kept the stock check independent of approval because a missing date can obscure a real shortage. For an operator investigating an anomaly, the quantities, source and responsible person are more useful than a single failed status. I also kept bank evidence separate so a lost response can be investigated without risking a duplicate debit.

See the [high-level design](docs/Galatiq-HLD.md), [reviewer guide](docs/Galatiq-LLD.md), [implementation notes](docs/implementation-notes.md) and [bootstrap evidence](docs/progress/S01.md).

<!-- Acme gallery v1 -->

[missing-zero]: docs/gallery/synthetic-correction-offline-7d2be3c15ad740d5924d09805e0ce8d7-15.md

## Official

| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|
| [01 · INV-1001](docs/gallery/case-01-original-offline-1a4fabf2ded84a4daee15d597dc621f0-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [02 · 1002](docs/gallery/case-02-original-offline-38d1c6d3dcaa4134bea188b7bb66ccda-3.md) | Inventory and integrity | GadgetX requested 20, available 5 | PENDING_VERIFICATION · STOCK_SHORT | Offline | PASS |
| [03 · INV-1003](docs/gallery/case-03-original-offline-b54bc1d5800740448b2ac418290f0b1c-3.md) | Inventory and integrity | FakeItem zero stock | PENDING_VERIFICATION · ZERO_STOCK | Offline | PASS |
| [04 · INV-1004](docs/gallery/case-04-original-offline-aacb3977934e4a59b25b6401c32b854a-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [05 · INV-1004](docs/gallery/case-05-original-offline-8599363768f546d7a5cf236d437d2647-8.md) | Inventory and integrity | inventory pass | WAIT_AP · STOCK_OK | Offline | PASS |
| [06 · INV-1005](docs/gallery/case-06-original-offline-8013476cbb504c8bb28e34447292ceac-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK, STOCK_SHORT | Offline | UNSPECIFIED |
| [07 · INV-1006](docs/gallery/case-07-original-offline-2edc02c9b5a04d26a921686a19345afb-4.md) | Inventory and integrity | inventory pass | PENDING_VERIFICATION · STOCK_OK | Offline | PASS |
| [08 · INV-1007](docs/gallery/case-08-original-offline-29aedd02c62d4d2cbc8961a83d0b3c78-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT, STOCK_OK | Offline | UNSPECIFIED |
| [09 · INV-1008](docs/gallery/case-09-original-offline-d7328c3e72674864b92a66f4a4d15276-5.md) | Inventory and integrity | missing SuperGizmo and MegaSprocket | PENDING_VERIFICATION · ITEM_MISSING | Offline | PASS |
| [10 · INV-1009](docs/gallery/case-10-original-offline-de7b26e5d35744728af9df7b85c2a3bf-3.md) | Inventory and integrity | negative quantity before aggregation | PENDING_VERIFICATION · INVALID_QUANTITY, STOCK_OK | Offline | PASS |
| [11 · INV-1010](docs/gallery/case-11-original-offline-5b11d94ae1224f63a688831ae81cd929-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK, ITEM_MISSING | Offline | UNSPECIFIED |
| [12 · INV-1011](docs/gallery/case-12-original-offline-258149d7dab9446386b7f815f6e88c0a-8.md) | Inventory and integrity | Unspecified | WAIT_AP · STOCK_OK | Offline | UNSPECIFIED |
| [13 · INV-1011](docs/gallery/case-13-original-offline-6c31a26944b540dd890a298297f86e9c-8.md) | Inventory and integrity | Unspecified | WAIT_AP · STOCK_OK | Offline | UNSPECIFIED |
| [14 · INV 1012](docs/gallery/case-14-original-offline-0b272593657544fd8321b16231f2fbc3-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · ITEM_MISSING, STOCK_OK | Offline | UNSPECIFIED |
| [15 · INV 1012](docs/gallery/case-15-original-offline-c625b5dbcc4948d8a84849a1cfc0cbce-3.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · ITEM_MISSING, STOCK_OK | Offline | UNSPECIFIED |
| [16 · INV-1013](docs/gallery/case-16-original-offline-80f1bb78df6b44dc84d3f7ecaffb8bbf-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT | Offline | UNSPECIFIED |
| [17 · INV-1013](docs/gallery/case-17-original-offline-0fcdcd82248e4b47ad8ce765f6c06753-5.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_SHORT | Offline | UNSPECIFIED |
| [18 · INV-1015](docs/gallery/case-18-original-offline-809de72161ad49528e47b7e2eedfe9c4-4.md) | Inventory and integrity | Unspecified | PENDING_VERIFICATION · STOCK_OK | Offline | UNSPECIFIED |
| [19 · INV-1016](docs/gallery/case-19-original-offline-124f8ebeec614a849890ae6e28264e75-5.md) | Inventory and integrity | missing WidgetC | PENDING_VERIFICATION · STOCK_OK, ITEM_MISSING | Offline | PASS |

## Extended

| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|
| [Synthetic · future plan](docs/gallery/synthetic-correction-offline-7d2be3c15ad740d5924d09805e0ce8d7-15.md) | Missing zero | L3 AP then VP, PLANNED | PLANNED · STOCK_OK | Offline | PASS |
| [Synthetic · due](docs/gallery/synthetic-correction-offline-7d2be3c15ad740d5924d09805e0ce8d7-17.md) | Missing zero | L3 AP then VP, PAID | PAID · STOCK_OK | Offline | PASS |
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

The default [manifest](data/evaluation/manifest.json) expands the 19 attested official documents and five synthetic trials. Official inventory expectations are partial. The [separate answer key](data/evaluation/labels.json) covers a clean $500 invoice under Limited and Assisted, a stock shortage and an injected preliminary amount. Only non-injected trials with verified decisions enter the matched comparisons. These are Offline workflow checks. No Live model accuracy or business savings can be inferred.

The report’s **Within C** section separates pre-policy corrections, regressions, incomplete reviews and synthetic probes. Missing prices and nonpositive improvements leave cost per net correction unavailable. See [the assessment contract](docs/implementation-notes.md#s19-review-and-blind-assessment) for sampling, evidence and disclosure rules.

Each invocation prints its generation, manifest fingerprint and archive path. The private POSIX workspace retains complete generations and atomically switches the current report link. See [the evaluation contract](docs/implementation-notes.md#s18-f70f72) for row fields, denominators and the dormant Live guard.

### Cash, operating metrics and private scenarios

In the local demo, switch to **CFO** and select a date in **Monday Morning Brief**. Choose a cash category to see the supporting invoices, then open a Decision Receipt. The weekly total includes its settled portion. The 7-day outlook is part of the 30-day outlook. Do not add these figures together.

**Metrics** defaults to 30 rolling days. AP can compare tasks with unique invoices, VP can check waits, IT can reconcile attempts and fees, and auditors can inspect evidence coverage. **Business Simulator** takes private assumptions for one horizon. For example, enter 12 months, 200000 of duplicate losses, 40 percent reduction and 60000 of implementation expense. The hypothetical net benefit is USD 20,000. [Report definitions](docs/implementation-notes.md#s20-cash-and-processing-cost) and [redacted examples](examples/finance.md) describe exclusions and missing evidence.

### Optional queue and reporting tools

Open **Tasks** as editor. Sort by effective or assigned priority. The priority filter always uses the assigned value. Security and unconfirmed transfers come first in the effective order. A missing plan leaves the original priority in place for routine work. To try warnings, use the synthetic IT account in **Settings** to set **Service target** to a positive number of hours. Return as editor, filter by **Warning** and follow the labeled link. Logging contact or transferring ownership keeps the original timer.

On CFO Home the four-week on-time table uses a common cutoff. An empty week shows N/A. **Download executive CSV** gives the selected brief's aggregate figures. On **Audit Trail**, **Download audit CSV** includes all visible events matching the filters across pages. Both downloads stay local. Reopening a link checks the current user's access again.

The demo enables four independent settings. See [F59 configuration and export columns](docs/implementation-notes.md#s21-queue-and-reporting-options) and [redacted observations](examples/reporting.md).

# Acme Payables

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
.venv/bin/python tools/check.py --through 13
```

The gate runs Ruff and pytest with socket denial and deadlines. The intentional blocked socket produces a warning. Add `--junit PATH` for a persistent XML report at a fresh path. Prefer an external directory or `.acme-local/` for local runs.

## Loopback workspace

Seed an AP exception, then open [Acme Payables](http://127.0.0.1:8311/) after starting the server.

```sh
.venv/bin/python main.py --invoice_path data/invoices/invoice_1002.txt --workspace .acme-local/demo
.venv/bin/python main.py --serve --workspace .acme-local/demo --port 8311 --mode offline
```

This demo assumes a trusted local machine. Anyone with local browser access can switch synthetic users. Start as editor, open an invoice and compare its receipt ID and cutoff with the CLI. Use **Demo user** and **Switch user** to change perspectives. On a phone open **Menu** first. IT sees exhausted jobs and settlement incidents. Use **Approvals** as approver or VP to see the versions that need your decision.

On Home or Invoices, use **Choose files** or drop PDF, TXT, CSV and JSON files, then **Submit invoices**. The limits are 10 MiB per file, 30 pages per PDF, 50 files and 50 MiB combined. An optional HTTPS Original Email link stays local until a person follows it. Bookmark **Batch results** for the ordered receipt. If the connection drops, resubmit the unchanged selection on the same page to recover the receipt. File acceptance alone never approves a payment.

Open **Tasks** as editor to claim work, inspect an ambiguous document or compare a disputed pair. Open the original item to link a replacement. Switch to manager to assign by synthetic Staff ID (editor or manager for verification work). Reading **Notifications** leaves work open. A duplicate retires the redundant record, a revision uses the newer source for a fresh review and a distinct ruling separates the pair. Uncertain settlement requires lookup first.

On a held version, choose a field to inspect its source. For a stock shortage, open verification with **Waiting On** set to `warehouse`. Record contacts with **Log Follow-up** and use **External reply** for evidence. No mail is sent. After an email or phone confirmation, request an exception expiring within seven days of that contact. Switch to manager to independently review it. Other holds still need their own resolution. A security investigation requires a response reference and an explicit conclusion for the highlighted passage.

Use an independent approver after an edit. For $15,000, approve as AP first and switch to VP for the second step. **Approve & Next** commits one decision. A stale page asks for review and leaves the unsent reason on screen. Return requests more evidence. Reject closes the version. The demo samples zero basis points by default. The server still records the draw before automatic L1 approval.

The worker continues eligible work on startup, including due simulated payments under the same demo policy as the CLI. It never supplies AP or VP decisions. Stop with Ctrl+C. Browser sessions expire on restart. Browser tests require loopback and Playwright Chromium from a local installation. Set `ACME_CHROMIUM` to a trusted installed executable if needed.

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

## P0 coverage

| Requirements | Implementation and evidence |
| --- | --- |
| F01–F06, F10–F14 | S01–S04 and S10 cover installation inputs, roles, immutable originals, PDF/TXT/CSV/JSON anchors, integer cents, SQL stock checks and repeat protection. T01–T03 and T16 include malformed files and threshold boundaries. |
| F20–F26 | S05–S07 cover scoped tools, independent critique, corrections, transport and accounting. T04, T05, T14 and T15 exercise injected errors and untrusted claims. |
| F30–F33 | S08 and S10 exercise review, human grants, self-approval exclusion and explicit simulations in T03–T06, T08 and T25. |
| F40, F42–F46 | S09 and S10 test competing resumes, process death, lookup, retry and reissue in T07–T09, T16 and T24–T25. |
| F60, F75–F76, F78 | [CLI tests](tests/stages/test_s10_cli.py), [receipt query](acme/projections/receipt.py), [official reader](acme/evaluation/official.py) and [gate evidence](docs/progress/S10.md). |

## Limits and rationale

The local demo trusts the host and synthetic identities. It uses a seeded payee directory, fixed policy and zero scheduling buffer. Real supplier verification, bank connectivity and production authentication are absent. The browser, assisted workflows, replay and multi-arm evaluation are later work. No Live experiment, model-quality comparison or savings measurement is claimed.

For authorized Live testing only, the dormant adapter requires server-side `ACME_ENABLE_LIVE=1`, `GROK_MODEL`, `XAI_API_KEY` and `ACME_LIVE_SHA256` matching the approved file. The opt-in command is `python main.py --invoice_path=data/invoices/invoice1.txt --mode=live --isolated-eval`. It can transmit minimized data and incur charges. Never put credentials in arguments. Only an injected HTTP transport was tested. Offline evaluation uses `--mode=offline --isolated-eval` and cannot dispatch.

I kept the stock check independent of approval because a missing date can obscure a real shortage. For an operator investigating an anomaly, the quantities, source and responsible person are more useful than a single failed status. I also kept bank evidence separate so a lost response can be investigated without risking a duplicate debit.

See the [high-level design](docs/Galatiq-HLD.md), [reviewer guide](docs/Galatiq-LLD.md), [implementation notes](docs/implementation-notes.md) and [bootstrap evidence](docs/progress/S01.md).

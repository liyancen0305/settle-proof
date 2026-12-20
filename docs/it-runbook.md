# IT runbook

Use a trusted local host, synthetic roles and simulated payments only. Complete [Offline setup](../README.md#offline-setup) and activate the environment from the repository root. Keep each drill private. Never share workspace files or raw logs.

## Reviewer profiles

Run `./start.sh`, `./start.sh --profile payments` or `./start.sh --profile history` from the repository root. Check the printed loopback port, especially if 8330, 8331 or 8332 is busy. The first launch installs the locked packages. The history profile creates 108 synthetic invoices and may take several minutes. Do not share directories across profiles. Stop with Ctrl+C and wait for shutdown before restarting the same command. Startup may reconcile an uncertain outcome by the original payment ID. Never resubmit it. Do not remove markers or reinitialize storage to fix an error.

Use **it → Home** for worker health, **Claim**, **Technical feedback**, controlled repair and emergency dispatch controls. Claim records the incident owner only. A missing or stale expected heartbeat needs investigation even with an empty queue. The idle page refreshes once a minute unless you are interacting with it. Verify the original incident before proposing recovery. Pausing blocks new dispatch. It cannot recall a transfer already submitted. An independent **it_peer** can review a resume request with supporting evidence. Approval does not remove holds.

Fresh profiles use a 24-hour service target, 8,000-token warning and 10,000-token hard limit per invoice. Existing workspaces retain their policy. Worker retries are fixed at three attempts with one- and four-second intervals and up to one second jitter. The remote adapter has a fixed 20-second timeout. An offline installation cannot test a remote connection. The mock diagnostic in the test suite uses no secrets or invoice data.

## Startup and health

```sh
. .venv/bin/activate
demo=$(mktemp -d)
python main.py --workspace "$demo" --invoice_path=data/invoices/invoice_1002.txt
python main.py --workspace "$demo" --serve --mode offline --port 8311
```

For a restart, reuse the original directory and run only the serve line. Startup can continue eligible work. Stop with Ctrl+C and wait for exit. Sessions expire on restart.

Open [loopback](http://127.0.0.1:8311/), choose **Demo user** → **it** → **Switch user**. In **IT Home**, refresh to compare worker heartbeat age, ready count, oldest eligible age, last successful review and unknown payments. A new hold can have no completed review. A stalled heartbeat with growing backlog warrants pause and investigation. Record the incident and last healthy checkpoint privately. Investigate unknown payments first.

## Budget and takeover

1. Under **Model usage**, check the displayed monthly window and zone, settled USD and sources, unresolved fees, reserved amounts and remaining balance. For the invoice compare settled and pending tokens with soft and hard limits. Soft is a warning. A hard stop leaves review incomplete. A timeout can still be billable. Reconcile usage before allowing more work.
2. The demo starts at Monitor, USD 100 monthly. Monitor does not enforce that ceiling. In **Settings → Technical configuration**, as it select **Monthly maximum · USD**, enter an approved decimal value and reason, then **Propose change**. In another browser context it_peer checks the revision and before/after, enters a reason and selects **Approve change**. Repeat for **Monthly mode** with `Enforce`. Check effective values. Unknown bounds must block enforced spending. Never relax a limit to clear a job.
3. For the dead-letter queue (DLQ), expand **IT Home → Needs intervention**. Check cause, owner, attempts, last successful stage, checkpoint, restricted trace and allowance. For a repairable transient failure first verify restoration. Choose DEPENDENCY_RESTORED or TRANSPORT_RESTORED as applicable, supply a local evidence reference and reason and select **Repair job** once. Refresh and follow the linked repair. Leave blocked or unexplained failures open.
4. AP takeover uses **editor → Home → Open tasks by priority**. Claim the task, read the missing checks and record evidence with a reason. Use **Manual recommendation** or enter an external case reference and **Record handoff**. A reported payment requires **Investigate external payment**. No handoff supplies missing review or authorization. Keep BUDGET_HOLD with AP and involve IT for unresolved usage.

## Restart after lost acknowledgement

T07 is a restart of intact stores. Rehearse a Synthetic process death after acceptance in a separate terminal with the environment active.

```sh
python main.py --scenario=payment-recovery --mode=offline --workspace "$(mktemp -d)"
python -m pytest -q --disable-socket tests/stages/test_s10_cli.py -k 't07_recovery or t07_unavailable'
```

The scenario restarts automatically. At bank_committed the simulated ledger already counts one while local payment is DISPATCHING. Match payment_id across bank_committed and due. Compare ledger_reference at bank_committed with bank_reference at due. Require PAID with the same reference and one ledger debit. The second test injects a lookup outage and verifies recovery after availability returns.

For an incident in the demo, preserve the original invoice ID, payment ID, amount, beneficiary and version privately. Do not upload again, replace the key or submit another payment.

1. IT pauses automation and restarts against the same stores if needed. Check **IT Home** for the original ID. If already settled by startup lookup, verify the transaction in **Payments → Settled**.
2. For **Payment unconfirmed · Do not retry**, IT records technical evidence from **IT Home → Payment unconfirmed**. AP editor independently checks the obligation and records the business disposition. IT selects **Look up original payment** in IT Home. Lookup can run during pause.
3. On unavailable or inconclusive lookup, leave UNKNOWN with IT and AP (CLI investigation exit 4). Preserve evidence and repeat lookup only after service recovery. No second send. Escalate any mismatch. A human comment cannot establish settlement.
4. On a confirmed match compare the timeline, payment reference and independent ledger. Require one debit for the obligation. Check all other outstanding IDs before seeking resume. General invoice resume can dispatch eligible work and is unsuitable as a lookup-only command.

## Restore an older snapshot

T23 applies when application history is lost. Only use an authorized disposable Offline demo, paused as it with no active workers. Keep its original independent bank accessible. Replace PATH with the paused owner directory, SNAPSHOT with an unused sibling backup path and FRESH_PATH with another unused sibling. Never restore over the source.

```sh
python main.py --workspace PATH --backup SNAPSHOT
python main.py --workspace PATH --restore SNAPSHOT --destination FRESH_PATH
python main.py --workspace FRESH_PATH --reconcile-restore
```

Check the workspace and ledger identities, snapshot, generation, journal range, pause revision, unresolved count and next actions. Restore retires the previous dispatcher. Start only the new owner with `python main.py --workspace FRESH_PATH --serve --port 8311`. Exit zero alone never authorizes resume.

- **Known plan** requires the original matched transaction and lookup evidence. Confirm **IT Home → Restore reconciliation** covers the current journal. Even zero unresolved leaves automation paused.
- **Snapshot before allocation** can omit an ID paid later. An unmatched journal entry blocks dispatch even with exactly one debit. IT and AP verify linkage using a complete registered backup of the same ledger. Stop workers, restore that backup from the paused current owner into another unused path and reconcile again.
- **Incomplete journal**, missing bank, conflicting evidence or interrupted restore requires containment. Preserve both stores, reject incomplete copies, obtain authoritative coverage and rerun reconciliation. No verified coverage means no resume. A blank replacement ledger is unsafe.

Reproduce the [disposable drill](../examples/recovery.md) with `python -m pytest -q --disable-socket tests/stages/test_s22_recovery.py -k 't23 and not browser'`.

## Pause and resume

As **it**, open **Settings → Emergency controls**, enter the incident reason and select **Pause automation**. Verify the effective revision. This cannot cancel an accepted transfer. After reconciling outstanding payments and correcting the cause, enter a reason and recovery evidence and select **Request resume**. In a separate session **it_peer** independently verifies the current revision, coverage and evidence, enters a reason and selects **Approve resume** or **Reject**. A new pause invalidates the request. Refresh and verify status and heartbeat. Reconcile any newer journal entries first. Existing invoice holds and final eligibility checks remain in force.

## Upgrade checks

Before accepting the local release, run the [complete gate and clean rehearsal](../README.md#release-rehearsal). Each store applies its pending schema versions together. On startup failure preserve all stores and originals, keep dispatch stopped and check the last backup and migration evidence. Never edit version markers to force a reopen. See the [release review](final-review.md) for the failed-upgrade test.

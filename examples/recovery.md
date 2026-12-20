# Local mock-bank recovery drill

Use a private Offline demo. All actors are synthetic. Keep the original workspace and its independent bank in place. Never distribute these directories. In Settings as it, record an emergency pause and a reason. Stop the server and allow workers to finish. Choose unused sibling paths under a private parent. In a shell with the prepared Python environment active, replace PATH, SNAPSHOT and FRESH_PATH with those paths.

```sh
python main.py --workspace PATH --backup SNAPSHOT
python main.py --workspace PATH --restore SNAPSHOT --destination FRESH_PATH
python main.py --workspace FRESH_PATH --reconcile-restore
```

Each command prints a structured maintenance event. Compare workspace, ledger, snapshot, generation, journal_start, journal_end and pause_revision. Unresolved is unknown until reconciliation. An exit code of zero means the inspection ran. Check unresolved, paused and next_actions before proceeding. A successful restore retires the source dispatcher. Use FRESH_PATH for subsequent operations. Never substitute a blank bank.

- A clean report still leaves automation paused. Open the restored demo with `python main.py --workspace FRESH_PATH --serve`. Inspect IT Home and the original bank reference. In Settings as it request resume against this revision with a reason and evidence. As it_peer independently review the evidence and approve. A later entry requires fresh coverage. Each eligible dispatch goes through the normal final checks.
- For a known paid key, verify the receipt has the original transaction and a lookup observation. Do not issue another transfer. For an unlinked ID, have IT and AP compare the bank reference with a known complete, registered backup of the same ledger. Stop workers again. From the paused restored owner repeat restore into another unused directory using that complete backup, then reconcile again. Confirm the immutable obligation and paid receipt before seeking approval. Retain the earlier incident record.
- If history is incomplete, contradictory, pending, unlinked or unavailable, keep the workspace paused. Preserve both stores. Investigate authoritative evidence and repeat reconciliation only after coverage is available. A failed or interrupted copy is never reused. If no complete record exists there is no supported release. The local drill cannot reconstruct a lost bank.

For the executable pre-ID and planned-ID scenarios, run the following command from the repository root. It uses disposable paths and reads the independent journal to count debits.

```sh
.venv/bin/python -m pytest -q --disable-socket tests/stages/test_s22_recovery.py -k 't23 and not browser'
```

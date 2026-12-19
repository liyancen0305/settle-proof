# Acme Payables

S01 provides an offline case inventory, workspace bootstrap and cumulative acceptance gate. The software runs from this checkout with Python 3.11+ and no provider credentials. Tested with Python 3.12.3 on Linux. Use a wheel directory matching the interpreter and platform.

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
.venv/bin/python tools/check.py --through 01
```

The gate runs Ruff and pytest with socket denial and deadlines. The intentional blocked socket produces a warning. Add `--junit PATH` for a persistent XML report at a fresh path. Prefer an external directory or `.acme-local/` for local runs.

## Current limits

The planned case command `python main.py --invoice_path=data/invoices/invoice1.txt` returns `UNSUPPORTED_STAGE` and exit 2. CLI selection and validation work. Storage migrations, processing, review, approval, simulated payments, replay and UI remain planned. No inference, live experiment or payment was performed. Offline is the default. Mode selection alone grants no authority.

I kept inventory expectations separate from the application so an unexpected quantity can be investigated against independent evidence. A matching file digest establishes input coverage only.

See the [high-level design](docs/Galatiq-HLD.md), [reviewer guide](docs/Galatiq-LLD.md), [implementation notes](docs/implementation-notes.md) and [bootstrap evidence](docs/progress/S01.md).

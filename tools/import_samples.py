import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from acme.evaluation.samples import attestations, import_samples, verify  # noqa: E402


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--source", type=Path)
    choice.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    dest = ROOT / "data/invoices"
    manifest = ROOT / "data/official-manifest.json"
    try:
        if args.verify_only:
            count = len(verify(dest, attestations(manifest)))
        else:
            count = import_samples(args.source, dest, manifest)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        detail = (
            str(exc)
            if type(exc) is ValueError
            else "invalid manifest or inaccessible directory"
        )
        parser.exit(2, f"Coverage gap: {detail}\n")
    print(f"Verified {count} official files.")


if __name__ == "__main__":
    main()

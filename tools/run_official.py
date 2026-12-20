import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acme.evaluation.official import run  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    try:
        result = run(parser.parse_args().workspace)
    except (ValueError, OSError):
        parser.error("Use a fresh workspace and verify official inputs.")
    print("reports/official/index.json")
    raise SystemExit(0 if result["passed"] else 1)

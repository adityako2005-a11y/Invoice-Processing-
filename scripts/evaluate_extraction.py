"""Run the sample invoices through the real Claude API and compare the key fields.

This makes one paid API call per readable sample, and three for the file that holds two invoices (33 in all).
Run from the project root:  python scripts/evaluate_extraction.py
"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apkit.pipeline import process  # noqa: E402


def main():
    expected = json.loads((ROOT / "data/expected_results.json").read_text())
    failures = 0
    with tempfile.TemporaryDirectory() as folder:
        for name, case in sorted(expected.items()):
            result = process(name, (ROOT / "samples" / name).read_bytes(), db=Path(folder) / "eval.db")
            problems = []
            if case["expected_status"] == "processing_error":
                if result["status"] != "processing_error":
                    problems.append(f"status {result['status']}")
            elif result["status"] == "processing_error":
                problems.append(result["message"])
            for field, want in (case["expected_fields"] or {}).items():
                got = (result["invoice"] or {}).get(field)
                if got != want:
                    problems.append(f"{field}: expected {want!r}, got {got!r}")
            if name.startswith("11_") and "total_amount" not in (result["invoice"] or {}).get("unreadable_fields", []):
                problems.append("smudged total was not flagged as unreadable")
            if name.startswith("15_") and result["status"] != "rejected":
                problems.append("quotation was not rejected")
            failures += bool(problems)
            print(f"{'FAIL' if problems else 'ok  '}  {name}  [{result['status']}]  {'; '.join(problems)}")
    print(f"\n{len(expected) - failures}/{len(expected)} passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

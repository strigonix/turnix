"""Reject missing, empty, or insufficient Cobertura line coverage."""

import argparse
from pathlib import Path

from defusedxml.ElementTree import parse

MINIMUM_PERCENT = 80


def check_coverage(report: Path) -> tuple[int, int]:
    root = parse(report, forbid_entities=True, forbid_external=True).getroot()
    if root is None or root.tag != "coverage":
        raise ValueError("Expected a Cobertura coverage report.")
    valid = int(root.attrib["lines-valid"])
    covered = int(root.attrib["lines-covered"])
    if valid <= 0 or not 0 <= covered <= valid:
        raise ValueError("The coverage report has no valid line counts.")
    if covered * 100 < MINIMUM_PERCENT * valid:
        raise ValueError(f"{covered}/{valid} lines covered. Minimum: {MINIMUM_PERCENT}%.")
    return covered, valid


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        covered, valid = check_coverage(args.report)
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(str(error)) from error
    print(f"{covered}/{valid} lines covered ({100 * covered / valid:.2f}%).")


if __name__ == "__main__":
    main()

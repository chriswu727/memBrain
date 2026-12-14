"""Additional stress probe for less familiar predicates. No runtime fitting or parameter selection."""
import sys
from pathlib import Path

import compare

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--output":
        raise SystemExit("Run with --output PATH")
    study = compare.study
    study.HERE = Path(__file__).resolve().parent
    study.BLIND = {"predicates-en.json": 24, "predicates-zh.json": 24}
    study.main()

#!/usr/bin/env python3
"""Print any FOX_*/OF_* variable flagged obsolete/deprecated/removed in orangefox.mk."""

import re
import sys


def main():
    if len(sys.argv) < 2:
        return
    lines = open(sys.argv[1], errors="ignore").read().splitlines()
    bad = set()
    for i, line in enumerate(lines):
        low = line.lower()
        if "$(error" in low and any(k in low for k in ("obsolete", "deprecated", "removed")):
            if i > 0:
                bad.update(re.findall(r"\b(?:FOX|OF)_[A-Z0-9_]+\b", lines[i - 1]))
            m = re.search(r"\"((?:FOX|OF)_[A-Z0-9_]+)\"\s+is\s+(?:obsolete|deprecated|removed)", line, re.I)
            if m:
                bad.add(m.group(1))
    print(" ".join(sorted(bad)))


if __name__ == "__main__":
    main()

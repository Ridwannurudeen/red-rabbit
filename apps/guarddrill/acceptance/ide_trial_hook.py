"""Stand_In hook for the five IDE exit-code trials.

Usage: python ide_trial_hook.py <exit_code>

Exits with the code given as its first argument and writes one line to
standard error. Reads nothing and touches no file. Run by the Driver's
trial hook in the Kiro IDE, never by the test suite.
"""

from __future__ import annotations

import sys


def main(argv: list[str]) -> int:
    try:
        code = int(argv[1]) if len(argv) > 1 else 1
    except ValueError:
        code = 1
    sys.stderr.write(f"ide_trial_hook: exiting with code {code}\n")
    sys.stderr.flush()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))

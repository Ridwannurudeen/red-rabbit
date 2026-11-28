"""Check the acceptance run of the planter on sample B (Requirement 17).

Plain script, not a test. It reads the Planter_Record of the plant Out_Folder, the
Drill_Record of the drill Out_Folder, the sample B Requirements_File and the sign-off
file, and prints one line per finding. It starts no process and no ``kiro-cli``.

    python apps/line/acceptance-planter-sample-b/check_acceptance.py --plant-exit 0 --drill-exit 0

The exit code is 0 when every finding passes and 1 otherwise.

The logic lives in ``line.acceptance`` (the same check runs as
``python -m line acceptance check``). This file only forwards to it, so the script path of the
runbook keeps working. The sample B requirements file is found from the environment variable
``RED_RABBIT_SAMPLE_B``, or in the folder ``red-rabbit-sample-b`` next to the repository.
"""

from __future__ import annotations

import sys
from pathlib import Path

_APP_DIR = Path(__file__).resolve().parents[1]
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

from line.acceptance import check_main, findings, parse_signoff, render  # noqa: E402

__all__ = ["findings", "main", "parse_signoff", "render"]


def main(argv: list[str] | None = None) -> int:
    return check_main(argv, Path(__file__).resolve().parent)


if __name__ == "__main__":
    sys.exit(main())

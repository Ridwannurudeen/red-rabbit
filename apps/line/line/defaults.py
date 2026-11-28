"""The Slice Drill's defaults, file names and exit codes. Constants only.

A test compares each value with the engine's own (``drillcmd`` and the legacy parser), so a
drift between the two fails the suite.
"""

from __future__ import annotations

DEFAULT_GATES = ("examples", "full", "reviewer")
DEFAULT_SEEDS = (0,)
DEFAULT_KIRO_CLI = ("kiro-cli",)
DEFAULT_PER_PROMISE = "3"

RECORD_NAME = "drill-record.json"
TEXT_NAME = "promise-map.txt"
HTML_NAME = "promise-map.html"
PLANTER_RECORD_NAME = "planter-record.json"

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2

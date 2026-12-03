"""Entry point for ``python -m line``."""

import os
import sys

# Before any other import: the drill must write no bytecode (no __pycache__) into the repository it drills,
# whether or not the caller set PYTHONDONTWRITEBYTECODE. Children inherit the variable.
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
from line import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:]))

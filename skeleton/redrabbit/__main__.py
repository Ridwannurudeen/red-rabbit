"""Entry point for ``python -m redrabbit``."""

import os
import sys

# Before any other import: the drill must write no bytecode (no __pycache__) into the repository it drills,
# whether or not the caller set PYTHONDONTWRITEBYTECODE. Children inherit the variable.
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
from redrabbit.replay import main  # noqa: E402


def _dispatch(argv: list[str]) -> int:
    if argv and argv[0] == "live":
        from redrabbit import live

        return live.main(argv[1:])
    if argv and argv[0] == "containment":
        from redrabbit import containment

        return containment.main(argv[1:])
    return main(argv)


if __name__ == "__main__":
    sys.exit(_dispatch(sys.argv[1:]))

"""Entry point for ``python -m redrabbit``."""

import sys

from redrabbit.replay import main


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

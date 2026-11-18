"""Entry point for ``python -m redrabbit``."""

import sys

from redrabbit.replay import main

if __name__ == "__main__":
    sys.exit(main())

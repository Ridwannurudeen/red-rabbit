"""Entry point for ``python -m line``."""

import sys

from line import cli

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:]))

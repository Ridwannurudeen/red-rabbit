"""Entry point for ``python -m guarddrill.census``."""

import sys

from guarddrill.census import cli

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:]))

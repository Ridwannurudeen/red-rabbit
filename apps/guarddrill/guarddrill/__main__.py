"""Entry point for ``python -m guarddrill``."""

import sys

from guarddrill import cli

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:]))

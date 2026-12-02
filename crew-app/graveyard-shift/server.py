"""Entry point of the Graveyard Shift MCP server (the command in app.json)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from graveyard_shift.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

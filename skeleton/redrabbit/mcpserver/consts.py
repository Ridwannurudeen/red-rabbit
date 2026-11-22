"""Constants of the MCP server framework."""

from __future__ import annotations

# Protocol versions the Server can answer with. The first one is the fallback.
PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-06-18", "2025-03-26", "2024-11-05")
FALLBACK_PROTOCOL_VERSION = PROTOCOL_VERSIONS[0]

# Longest time (seconds) that a start tool or a status tool waits for a Job.
DEFAULT_WAIT_SECONDS = 20
MAX_WAIT_SECONDS = 120

# Longest Request_Line in bytes, not counting the LF.
MAX_LINE_BYTES = 1_048_576

# Argument limits.
MAX_PATH_CHARS = 4096
MAX_TASK_CHARS = 64
MAX_TIMEOUT_SECONDS = 3600

# Result size limits.
MAX_CHANGED_PATHS_LISTED = 20
MAX_STDERR_TAIL_CHARS = 2000
MAX_CAPTURE_BYTES = 1_048_576

# Job_Id: 32 lowercase hexadecimal characters.
JOB_ID_LENGTH = 32

# Folder names under the system temporary directory.
OUT_PARENT_NAME = "red-rabbit-out"
RABBITS_PARENT_PREFIX = "red-rabbit-mcp-"

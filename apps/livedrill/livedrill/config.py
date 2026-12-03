"""Every limit, name and fixed message of the live drill, in one place.

No message here is built from a request. A rejection or a failure answers with one of these
strings and nothing else, so no part of a request or of an exception can leave through it.
"""

from __future__ import annotations

import re

HOST = "127.0.0.1"
PORT = 8787

# Request limits (requirements 2.1 to 2.4).
MAX_BODY_BYTES = 16384
MAX_SOURCE_BYTES = 8192
MAX_SOURCE_LINES = 200

# Concurrency (requirement 7.3).
MAX_VALIDATING = 2
MAX_RUNNING = 2
MAX_WAITING = 8
QUEUE_WAIT_SECONDS = 90.0
MAX_CONNECTIONS = 64
CONNECTION_TIMEOUT_SECONDS = 10.0
RETRY_AFTER_SECONDS = 20

# The container (requirement 4).
RUN_TIMEOUT_SECONDS = 60.0
GATE_TIMEOUT_SECONDS = 25
MAX_OUTPUT_BYTES = 262144
MAX_TEXT_CHARS = 2048
MAX_FAILING_TESTS = 40
MAX_TEST_ID_CHARS = 300
RM_TIMEOUT_SECONDS = 20.0

DEFAULT_IMAGE = "rr-livedrill:1"
IMAGE_RE = re.compile(r"[a-z0-9][a-z0-9._/-]{0,100}:[A-Za-z0-9][A-Za-z0-9._-]{0,60}")
CONTAINER_PREFIX = "rrdrill-"
LABEL = "rrdrill=1"
NAME_RE = re.compile(r"rrdrill-[0-9a-f]{32}")

# The pinned exhibit (requirement 1.2).
PROMISES = ("AC-1", "AC-2", "AC-3", "AC-4", "AC-6", "AC-7")
GATES = (("before", "Tests before"), ("after", "Tests after"))
PINNED_TEST_COUNTS = {"before": 28, "after": 42}
VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN")
LIVE_LABEL = "Live run, not a committed record"

# Path prefixes that the scrubber replaces (requirement 8.1): the container's own tree, then
# the places a host path could start. The container mounts no host path, so these are a second
# line of defence and the first is that there is nothing to show.
TREE_PREFIXES = ("/tmp/w/before", "/tmp/w/after", "/tmp/w", "/opt/rr/tree", "/opt/rr")
HOST_PREFIXES = ("/home/", "/root/", "/Users/", "/var/lib/", "/srv/", "/mnt/", "C:\\", "C:/")

# Fixed messages. The key is the rejection code.
MESSAGES = {
    "bad_json": "The request is not a JSON object with exactly the keys promise and source.",
    "bad_promise": "The promise is not one of the six promises of the exhibit.",
    "bad_source": "The source is not valid text of at most 8192 bytes and 200 lines.",
    "bad_function": "The source must be exactly one function definition and nothing else.",
    "bad_signature": "The function must keep the name and the signature of the pinned function.",
    "bad_file": "The file built from your function may differ from the pinned file only inside the function. Remove comments before the def line and after the last statement.",
    "too_large": "The request body is larger than 16384 bytes.",
    "bad_type": "The request must be a POST with the content type application/json.",
    "bad_method": "This method is not allowed here.",
    "not_found": "There is nothing at this address.",
    "busy": "The live drill is busy. Wait a little and press Run again.",
    "failed": "The live drill could not complete this run. Nothing was stored.",
    "length_required": "The request needs a Content-Length header.",
}
REASONS = {
    "timeout": "timeout",
    "output": "output too large",
    "failed": "the container did not report",
    "noreport": "the run did not report",
}
# The only diagnostic of a failing call (fix round R1, item 2). No assertion text, exception
# message, worker string or path fragment is ever shown.
FAILED_TEST_TEXT = "The test failed on this submission."

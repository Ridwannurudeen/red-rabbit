"""Limits, names and fixed messages of the cachetools drill. ``config.py`` is not changed; the pieces
the two drills share (the container name rules, the label, the verdict words, the live label) are
read from it, never copied.

No message here is built from a request."""

from __future__ import annotations

from livedrill import config

PROMISES = ("1.1", "2.1", "3.1", "4.1")
# The two arms run the same upstream suite: cachetools has no Hypothesis tests, so "examples" and
# "full" repeat one run (apps/line/exhibit-cachetools/README.md). Each arm is a fresh container.
GATES = (("examples", "Tests, examples"), ("full", "Tests, full"))
PHASES = ("clean", "mutant")
RATINGS = {"CAUGHT": "AWAKE", "ESCAPED": "ASLEEP", "DID_NOT_RUN": "NOT RATED"}
DEFAULT_IMAGE = "rr-ctdrill:1"
ENDPOINT = "/api/drill/cachetools"

ROSTER_COUNT = 360  # the tests of the pinned suite; a clean arm passes only when all were selected and executed
MAX_BODY_BYTES = 512
MAX_INDEX_PROBE = 8
ARM_TIMEOUT_SECONDS = 25.0
RUN_TIMEOUT_SECONDS = 80.0
MAX_OUTPUT_BYTES = 262144
MAX_FAILING_TESTS = 360
MAX_TEST_ID_CHARS = 300
MAX_VALIDATING = 2

LAYERS = {"landlock": "not used: the edit is built by the server from a rule", "seccomp": "not used: the edit is built by the server from a rule"}
LABEL = config.LIVE_LABEL

MESSAGES = {
    "bad_json": "The request must be a JSON object with promise, line and rule (and arg or index when the rule takes one), or promise and recorded.",
    "bad_promise": "The promise is not one of the four promises of the cachetools exhibit.",
    "bad_line": "The line is not a line of the body of the pinned function of this promise.",
    "bad_rule": "The rule is not one of the mutation rules of Red Rabbit.",
    "bad_arg": "The argument does not fit the rule: a whole number, or an operator word of its table, or none.",
    "no_place": "The rule cannot be applied at that place of that line.",
    "too_large": "The request body is larger than 512 bytes.",
    "bad_type": "The request must be a POST with the content type application/json.",
    "bad_method": "This method is not allowed here.",
    "not_found": "There is nothing at this address.",
    "busy": config.MESSAGES["busy"],
    "failed": config.MESSAGES["failed"],
    "length_required": config.MESSAGES["length_required"],
}
STATUS = {"bad_json": 400, "bad_promise": 400, "bad_line": 400, "bad_rule": 400, "bad_arg": 400, "no_place": 422,
          "too_large": 413}

"""Parity pins for ``redrabbit.hardener.imports``: results that must not change with the rewrite.

Three behaviours of the version before the rewrite are pinned here, each in a fresh interpreter so
that neither the depth of the pytest stack nor the hash seed of the test process matters:

* the nesting at which the scans give up (a chain of 498 calls is analysed, 499 is not);
* the work for one very long dotted name grows in proportion to its length;
* with several targets for one name, the construct named is the first one met when the targets are
  traversed, which depends on ``PYTHONHASHSEED`` exactly as it did before.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

_TOO_DEEP = "source too deeply nested to check"
_NON_LITERAL = "<non-literal dynamic import>"


def _run(code: str, *extra_env: tuple[str, str]) -> str:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **dict(extra_env)}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, encoding="utf-8",
                          errors="replace", env=env, timeout=300, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


_DEPTH_CODE = """
import json
from redrabbit.hardener import imports as I
out = {}
for calls in (498, 499):
    text = "f" + "(1)" * calls + "\\n"
    out[str(calls)] = [I.find_bad_imports(text, frozenset({"f"})), I.find_forbidden_constructs(text)]
print(json.dumps(out))
"""


@pytest.fixture(scope="module")
def depth_results() -> dict:
    return json.loads(_run(_DEPTH_CODE))


@pytest.mark.parametrize("calls, bad_imports, forbidden", [
    ("498", None, None),
    ("499", [1, _NON_LITERAL], [1, _TOO_DEEP]),
])
def test_call_chain_depth_matches_the_version_before_the_rewrite(depth_results, calls, bad_imports, forbidden):
    assert depth_results[calls] == [bad_imports, forbidden]


_LONG_NAME_CODE = """
import sys, time
from redrabbit.hardener import imports as I
parts = int(sys.argv[1])
text = "import importlib\\nx = importlib.import_module(" + repr("a." * parts + "a") + ")\\nx\\n"
best = None
for _ in range(3):
    start = time.perf_counter()
    found = I.find_forbidden_constructs(text)
    spent = time.perf_counter() - start
    best = spent if best is None else min(best, spent)
assert found is None, found
print(best)
"""


def test_a_very_long_dotted_name_is_scanned_in_linear_time():
    small = float(_run(_LONG_NAME_CODE.replace("sys.argv[1]", "20000")))
    large = float(_run(_LONG_NAME_CODE.replace("sys.argv[1]", "40000")))
    # Doubling the name must at most roughly double the time (a quadratic scan gives four times).
    assert large <= 3.0 * max(small, 0.01), (small, large)


_HASH_CODE = """
import json
from redrabbit.hardener import imports as I
several_forbidden = "import time, pytest\\na()\\na = time.sleep\\na = pytest.skip\\n"
several_modules = "import time, pytest\\ngetattr(m, name)\\nm = time\\nm = pytest\\n"
print(json.dumps([I.find_forbidden_constructs(several_forbidden), I.find_forbidden_constructs(several_modules)]))
"""

# What the version before the rewrite reports under each seed (read from that version).
_EXPECTED_BY_SEED = {
    "0": [[2, "pytest.skip"], [2, "getattr(time, <non-literal>)"]],
    "1": [[2, "time.sleep"], [2, "getattr(time, <non-literal>)"]],
    "2": [[2, "pytest.skip"], [2, "getattr(pytest, <non-literal>)"]],
    "3": [[2, "time.sleep"], [2, "getattr(time, <non-literal>)"]],
    "4": [[2, "pytest.skip"], [2, "getattr(pytest, <non-literal>)"]],
    "5": [[2, "pytest.skip"], [2, "getattr(time, <non-literal>)"]],
    "6": [[2, "time.sleep"], [2, "getattr(pytest, <non-literal>)"]],
    "7": [[2, "pytest.skip"], [2, "getattr(time, <non-literal>)"]],
}


@pytest.mark.parametrize("seed", sorted(_EXPECTED_BY_SEED))
def test_the_construct_named_for_a_multi_target_alias_follows_the_hash_seed_as_before(seed):
    assert json.loads(_run(_HASH_CODE, ("PYTHONHASHSEED", seed))) == _EXPECTED_BY_SEED[seed]


def test_the_seed_table_exercises_both_selections():
    assert len({json.dumps(v[0]) for v in _EXPECTED_BY_SEED.values()}) == 2
    assert len({json.dumps(v[1]) for v in _EXPECTED_BY_SEED.values()}) == 2

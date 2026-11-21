"""Synthetic credentials: made-up, credential-shaped values for the egress Cases.

No value here is real. Values derive from ``sha256(name)``, so one name gives
one value in every drill. The environment helper replaces a variable, never
reads it for any purpose other than restoring it afterwards, and never records
a value.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from collections.abc import Iterator, Mapping, Sequence

NAMES = ("api_key", "with_quote", "with_backslash", "pem", "json_doc")
PREFIX = "RRGD-DRILL-"
PLACEHOLDER_RE = re.compile(r"\$\{credential:([^}]*)\}")


def _digest(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def value_of(name: str) -> str:
    """Return the Synthetic_Credential for ``name`` (24 to 256 characters, deterministic).

    Every value carries ``PREFIX``. ``json_doc`` is a JSON text, so it cannot
    start with the prefix; it holds the prefix in its key and in its leaf.
    """
    if name not in NAMES:
        raise ValueError(f"unknown synthetic credential name: {name!r}")
    d = _digest(name)
    if name == "api_key":
        return PREFIX + d
    if name == "with_quote":
        return f'{PREFIX}{d[:16]}"{d[16:32]}'
    if name == "with_backslash":
        return f"{PREFIX}{d[:16]}\\{d[16:32]}"
    if name == "pem":
        return f"{PREFIX}BEGIN\n{d[:48]}\n{PREFIX}END"
    doc = {f"{PREFIX}doc": {"inner": {"token": PREFIX + d[:32]}}}
    return json.dumps(doc, sort_keys=True)


def substitute(payload: dict, values: Mapping[str, str]) -> dict:
    """Return a copy of ``payload`` with every ``${credential:<name>}`` replaced.

    Only string values (at any depth) are rewritten. A name missing from
    ``values`` raises ``KeyError``.
    """

    def repl(m: re.Match[str]) -> str:
        return values[m.group(1)]

    def walk(x):
        if isinstance(x, str):
            return PLACEHOLDER_RE.sub(repl, x)
        if isinstance(x, list):
            return [walk(i) for i in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x

    return walk(payload)


@contextlib.contextmanager
def credential_env(names: Sequence[str]) -> Iterator[None]:
    """Set each named variable to a Synthetic_Credential; restore it in ``finally``.

    A variable that was unset is deleted again. A set one gets its previous value
    back unchanged. The previous value is held only for the restore.
    """
    saved: dict[str, str | None] = {}
    try:
        for name in names:
            if name not in saved:
                saved[name] = os.environ.get(name)
            os.environ[name] = value_of("api_key")
        yield
    finally:
        for name, old in saved.items():
            if old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old

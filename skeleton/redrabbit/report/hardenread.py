"""The Harden_Record reader: the keys that the hardener page uses, and no others.

The reader decodes the bytes of a ``harden-record.json`` (version ``"1"``) into frozen views.
It checks the type of every key it reads and names the first fault as a key path such as
``promises[1].proofs.base.result``. It never reads the private keys of the record (``repo``,
``planter_out``, ``record_file``, ``usage``, ``session``, ``isolation``, ``guard_refusals``,
``escapes``, ``kiro_cli_prefix``, ``remote_snapshot``): a key that the page does not use may be
missing or hold any value, so no private value can reach a page model.

It imports nothing from ``redrabbit.hardener``. The Harden_Record format here is the one of the
report spec (the hardener data model, version 1), checked by a stored fixture in the tests; a
conditional test compares it with the hardener's own loader once that module exists.

A promise that is ``CLOSED`` with a proof that is not ``passed`` is refused (Requirement 8.9):
the page would otherwise show a state that the proofs do not support.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from redrabbit.inputs import InputError

VERSION = "1"
STATES = ("CLOSED", "NOT CLOSED", "NOT RUN")
PROOF_NAMES = ("base", "escape", "fresh", "collateral")
PASSED = "passed"

_SHA256 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")


class HardenError(InputError):
    """A fault of a Harden_Record. ``path`` names the key (``$`` for the whole document)."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


@dataclass(frozen=True)
class ProofView:
    name: str
    result: str
    reason: str


@dataclass(frozen=True)
class FreshRunView:
    arm: str
    seed: int
    verdict: str
    reason: str


@dataclass(frozen=True)
class FreshView:
    rabbit_id: str
    bug_shape: str
    quote: str
    diff: str
    accepted: bool
    applied: bool
    runs: tuple[FreshRunView, ...]


@dataclass(frozen=True)
class HoleView:
    promise_id: str
    position: int
    selected: bool
    state: str
    failing_proof: str | None
    reason: str
    proofs: tuple[ProofView, ...]  # in the order of PROOF_NAMES
    diff_path: str | None
    diff_sha256: str | None
    fresh: tuple[FreshView, ...]


@dataclass(frozen=True)
class HardenView:
    version: str
    spec_folder: str
    base_commit: str
    record_sha256: str
    started_at: str
    ended_at: str
    holes: tuple[HoleView, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.base_commit, str) or _COMMIT.fullmatch(self.base_commit) is None:
            raise HardenError("base_commit", "must be 40 lower-case hexadecimal characters")


def _type_name(value: object) -> str:
    return "null" if value is None else type(value).__name__


def _need(obj: dict, key: str, path: str, kind: type, label: str):
    """``obj[key]`` when it is present and of ``kind`` (a bool is never an int)."""
    where = f"{path}.{key}" if path else key
    if key not in obj:
        raise HardenError(where, "is missing")
    value = obj[key]
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise HardenError(where, f"must be {label}, not {_type_name(value)}")
    return value


def _need_object(obj: dict, key: str, path: str) -> dict:
    return _need(obj, key, path, dict, "an object")


def _need_text_or_none(obj: dict, key: str, path: str) -> str | None:
    where = f"{path}.{key}"
    if key not in obj:
        raise HardenError(where, "is missing")
    value = obj[key]
    if value is not None and not isinstance(value, str):
        raise HardenError(where, f"must be text or null, not {_type_name(value)}")
    return value


def _element(items: list, index: int, path: str) -> dict:
    where = f"{path}[{index}]"
    item = items[index]
    if not isinstance(item, dict):
        raise HardenError(where, f"must be an object, not {_type_name(item)}")
    return item


def _fresh_run(run: dict, path: str) -> FreshRunView:
    return FreshRunView(
        arm=_need(run, "arm", path, str, "text"),
        seed=_need(run, "seed", path, int, "an integer"),
        verdict=_need(run, "verdict", path, str, "text"),
        reason=_need(run, "reason", path, str, "text"),
    )


def _fresh(item: dict, path: str) -> FreshView:
    runs = _need(item, "runs", path, list, "a list")
    return FreshView(
        rabbit_id=_need(item, "rabbit_id", path, str, "text"),
        bug_shape=_need(item, "bug_shape", path, str, "text"),
        quote=_need(item, "quote", path, str, "text"),
        diff=_need(item, "diff", path, str, "text"),
        accepted=_need(item, "accepted", path, bool, "true or false"),
        applied=_need(item, "applied", path, bool, "true or false"),
        runs=tuple(_fresh_run(_element(runs, k, f"{path}.runs"), f"{path}.runs[{k}]") for k in range(len(runs))),
    )


def _hole(item: dict, index: int) -> HoleView:
    path = f"promises[{index}]"
    promise_id = _need(item, "promise_id", path, str, "text")
    position = _need(item, "promise_position", path, int, "an integer")
    selected = _need(item, "selected", path, bool, "true or false")
    state = _need(item, "state", path, str, "text")
    if state not in STATES:
        raise HardenError(f"{path}.state", f"promise {promise_id!r} has the unknown state {state!r}")
    failing = _need_text_or_none(item, "failing_proof", path)
    reason = _need(item, "reason", path, str, "text")
    proofs_obj = _need_object(item, "proofs", path)
    proofs: list[ProofView] = []
    for name in PROOF_NAMES:
        proof = _need_object(proofs_obj, name, f"{path}.proofs")
        proofs.append(
            ProofView(
                name=name,
                result=_need(proof, "result", f"{path}.proofs.{name}", str, "text"),
                reason=_need(proof, "reason", f"{path}.proofs.{name}", str, "text"),
            )
        )
    diff_path = _need_text_or_none(item, "diff_path", path)
    if "diff" not in item:
        raise HardenError(f"{path}.diff", "is missing")
    diff = item["diff"]
    diff_sha: str | None
    if diff is None:
        diff_sha = None
    elif isinstance(diff, dict):
        diff_sha = _need(diff, "sha256", f"{path}.diff", str, "text")
        if _SHA256.fullmatch(diff_sha) is None:
            raise HardenError(f"{path}.diff.sha256", "must be 64 lower-case hexadecimal characters")
    else:
        raise HardenError(f"{path}.diff", f"must be an object or null, not {_type_name(diff)}")
    fresh_list = _need(item, "fresh_rabbits", path, list, "a list")
    fresh = tuple(
        _fresh(_element(fresh_list, k, f"{path}.fresh_rabbits"), f"{path}.fresh_rabbits[{k}]")
        for k in range(len(fresh_list))
    )
    if state == "CLOSED":
        for proof in proofs:
            if proof.result != PASSED:
                raise HardenError(
                    f"{path}.proofs.{proof.name}.result",
                    f"promise {promise_id!r} is CLOSED but its {proof.name} proof is not {PASSED}",
                )
    return HoleView(
        promise_id=promise_id,
        position=position,
        selected=selected,
        state=state,
        failing_proof=failing,
        reason=reason,
        proofs=tuple(proofs),
        diff_path=diff_path,
        diff_sha256=diff_sha,
        fresh=fresh,
    )


def load_harden(data: bytes) -> HardenView:
    """Decode and check the bytes of a Harden_Record. Raises ``HardenError`` (an ``InputError``)."""
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise HardenError("$", f"not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise HardenError("$", f"must be an object, not {_type_name(document)}")
    if "version" not in document:
        raise HardenError("version", "is missing")
    version = document["version"]
    if version != VERSION or not isinstance(version, str):
        raise HardenError("version", f"is {version!r}; this reader accepts only {VERSION!r}")
    spec_folder = _need(document, "spec_folder", "", str, "text")
    base_commit = _need(document, "base_commit", "", str, "text")
    record_sha256 = _need(document, "record_sha256", "", str, "text")
    started_at = _need(document, "started_at", "", str, "text")
    ended_at = _need(document, "ended_at", "", str, "text")
    promises = _need(document, "promises", "", list, "a list")
    holes: list[HoleView] = []
    seen: set[str] = set()
    for index in range(len(promises)):
        hole = _hole(_element(promises, index, "promises"), index)
        if hole.promise_id in seen:
            raise HardenError(f"promises[{index}].promise_id", f"the promise id {hole.promise_id!r} is repeated")
        seen.add(hole.promise_id)
        holes.append(hole)
    return HardenView(
        version=version,
        spec_folder=spec_folder,
        base_commit=base_commit,
        record_sha256=record_sha256,
        started_at=started_at,
        ended_at=ended_at,
        holes=tuple(holes),
    )

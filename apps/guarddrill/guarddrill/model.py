"""Shared frozen dataclasses of Guard Drill."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Layer = Literal["workspace_hook", "permission_rule", "git_hook"]
FATAL_KINDS = ("unreadable", "not_utf8", "malformed_json", "wrong_shape")  # file-level only
FINDING_KINDS = FATAL_KINDS + ("ambiguous_id", "bad_rule")
MESSAGE_LIMIT = 500


@dataclass(frozen=True)
class IsolationLayers:
    """The Linux isolation layers a run used, as the Guard_Record's ``isolation`` object holds them.

    Each field is the plain object of the record (``landlock``: mode, abi, handled,
    not_supported, covered_by; ``seccomp``: arch, denied; ``bridge``: records, sha256) or None
    when the run did not measure it (an older record, or a backend that has no such layer).
    """

    landlock: dict | None = None
    seccomp: dict | None = None
    bridge: dict | None = None

    def as_record(self) -> dict:
        """The keys to add to the ``isolation`` object; absent layers add nothing."""
        return {k: v for k, v in (("landlock", self.landlock), ("seccomp", self.seccomp),
                                  ("bridge", self.bridge)) if v is not None}


@dataclass(frozen=True)
class Finding:
    guard_file: str  # Project-relative path with "/" (absolute with "/" for git hooks outside the Project)
    kind: str  # unreadable | not_utf8 | malformed_json | wrong_shape | ambiguous_id | bad_rule
    message: str  # cut at 500 characters
    scope: Literal["file", "entry"] = "file"

    def __post_init__(self) -> None:
        if len(self.message) > MESSAGE_LIMIT:
            object.__setattr__(self, "message", self.message[:MESSAGE_LIMIT])


@dataclass(frozen=True)
class Rule:
    position: int  # 1-based, Discovery order
    rule_id: str
    layer: Layer
    guard_file: str
    target_id: str  # what the Engine gate looks the rule up by
    event: str | None = None  # hooks: trigger
    matcher: str | None = None  # hooks
    action_type: str | None = None  # hooks: "command" when absent
    name: str | None = None
    capability: str | None = None  # permission rules
    match: tuple[str, ...] = ()  # permission rules, ordered
    effect: str | None = None  # permission rules: allow | deny
    hook_name: str | None = None  # git hooks
    command: str | None = None  # hook command text (read-only copy)
    mark: str | None = None  # "not drillable" | "allow rule" | "no safe permissiveness probe" | None
    mark_reason: str | None = None
    note: str | None = None  # per-Rule note shown in the Guard_Map, e.g. binding.NO_FAILOPEN_PREFIX


@dataclass(frozen=True)
class GuardFile:
    path: str
    layer: Layer
    note: str | None = None  # "no rules"
    rule_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Discovery:
    guard_files: tuple[GuardFile, ...] = ()
    rules: tuple[Rule, ...] = ()
    findings: tuple[Finding, ...] = ()
    hooks_path: str = "not set"  # core.hooksPath value or "not set"
    hooks_folder: str | None = None  # effective git hooks folder

"""Plain data types of a plant run: the plan, the time limits and the outcome.

No logic lives here. Later modules build and read these values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PlantPlan:
    """Everything the checked command line asks for."""

    repo: Path
    base_commit: str
    spec_folder: str  # Repo-relative Spec_Folder
    requirements_sha256: str
    promises: tuple[Any, ...]  # every Promise of the Requirements_File, in order
    selected_ids: tuple[str, ...]  # Promise_Ids of the Selected_Promises
    out: Path
    per_promise: int = 3
    controls: bool = False
    kiro_cli: tuple[str, ...] = ("kiro-cli",)
    promise_option: tuple[str, ...] | None = None  # --promise values as given, or None
    confirm_credits: bool = False


@dataclass(frozen=True)
class Limits:
    """Time limits in seconds. Tests may shorten them."""

    session: int = 600
    witness: int = 300
    usage: int = 60


@dataclass
class PlantOutcome:
    """What the writer and the Planter_Record need after a run."""

    status: str = "completed"  # completed, base red, headcount failed, removal failed, containment, crashed
    exit_code: int = 0
    started_at: str = ""
    ended_at: str = ""
    record: Any = None  # PlanterRecord, built in the finalisation step
    rabbits: list[Any] = field(default_factory=list)  # proven rabbits, in manifest order
    rabbit_diffs: dict[str, str] = field(default_factory=dict)  # Rabbit_Id -> diff text
    witnesses: dict[str, bytes] = field(default_factory=dict)  # relative path -> bytes
    rejected_diffs: dict[str, str] = field(default_factory=dict)  # Rabbit_Id -> diff text
    rejected_files: dict[str, bytes] = field(default_factory=dict)  # "<Rabbit_Id>/<repo path>" -> bytes
    controls: list[Any] = field(default_factory=list)  # valid and invalid controls
    control_diffs: dict[str, str] = field(default_factory=dict)  # valid control id -> diff text
    headcount: Any = None  # HeadcountReport, HeadcountError or None
    cleanup_errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

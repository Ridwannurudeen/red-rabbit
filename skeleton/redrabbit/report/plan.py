"""The plan of one build: frozen data that ``build_site`` reads. No I/O here.

Strings in a ``Card`` (``heading``, the row labels and values) are already
escaped by ``text.h``. ``HardenSource.view`` and ``SpotInput.rounds`` name
``hardenread.HardenView`` and ``spot.Round`` as forward references: those modules
are built later, so they are imported for type checkers only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Mapping, Protocol, Sequence, runtime_checkable

from redrabbit.mapview import MapView
from redrabbit.records import DrillRecord
from redrabbit.report.allow import Privacy
from redrabbit.report.shell import NavItem
from redrabbit.report.sources import SourceFile
from redrabbit.report.text import NumberLedger

if TYPE_CHECKING:  # modules of later tasks; never imported at run time
    from redrabbit.report.hardenread import HardenView
    from redrabbit.report.rounds import Round2
    from redrabbit.report.spot import Round
    from redrabbit.report.trail import Trail


@dataclass(frozen=True)
class SourceInfo:
    """One line of the sources table and of the manifest."""

    kind: str
    run_id: str
    sha256: str
    location: str
    name: str


@dataclass(frozen=True)
class Card:
    """One card of the index Page. ``rows`` are ordered, already escaped (label, value) pairs."""

    kind: str
    heading: str
    rows: tuple[tuple[str, str], ...]
    link_name: str


@dataclass(frozen=True)
class DrillSource:
    source: SourceFile
    record: DrillRecord
    view: MapView
    n: int  # 1-based position among the --drill arguments


@dataclass(frozen=True)
class HardenSource:
    source: SourceFile
    view: HardenView
    n: int  # 1-based position among the --harden arguments
    drill_n: int | None  # n of the --drill whose sha256 equals record_sha256, else None
    diff_text_by_promise: Mapping[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class SpotInput:
    drill_n: int  # n of the --drill that --spot names
    rounds: tuple[Round, ...]


@dataclass(frozen=True)
class BuildContext:
    """What a provider needs to write its Pages."""

    title: str
    base_url: str
    repo_url: str | None
    nav: tuple[NavItem, ...]
    ledger: NumberLedger
    v2: bool = False  # a v2 site: the provider renders with ``shell.render_v2`` and the Repo_Url is ``repo_url``
    footer: str | None = None  # the footer markup of a v2 site (Requirement 24.4), passed to ``shell.render_v2``
    status: str | None = None  # the status pill of a v2 site (Requirement 28.2), passed to ``shell.render_v2``


@runtime_checkable
class Provider(Protocol):
    """A builder of pages that the shell does not own (the Guard_Site_Builder).

    Two members are optional, and ``allow.of_providers`` reads them with ``getattr`` for the
    Privacy_Record of the build (Requirement 15.11): ``labels()``, the exact labels that its pages
    generate from a fixed letter and a position (``R01``), and ``commits()``, the commit ids of its
    records whose 12-character prefix its pages show. A label or a commit of another form is dropped.
    """

    kind: str

    def sources(self) -> Sequence[SourceInfo]: ...

    def cards(self, ledger: NumberLedger) -> Sequence[Card]: ...

    def pages(self, ctx: BuildContext) -> Mapping[str, str]: ...


@dataclass(frozen=True)
class LivePromise:
    """One promise of the live drill: its spec text, the pinned function and the recorded rabbit's version."""

    promise_id: str
    spec_text: str  # the criterion text of the before record
    rabbit_id: str
    function: str  # the name of the one top-level function that the recorded diff changes
    path: str  # the repo-relative file that holds it
    pinned: str  # the function text at the exhibit pin
    recorded: str  # the same function with the recorded diff applied
    before: str  # the recorded verdict of the full test gate before Kiro's tests ("" when the record has none)
    after: str  # the same after Kiro's tests
    reviewer: str  # the recorded reviewer verdict for the recorded rabbit


@dataclass(frozen=True)
class LiveInput:
    """What ``drill.html`` reads from the pin: read by the command, never typed."""

    pin: str  # the exhibit pin commit
    promises: tuple[LivePromise, ...]


@dataclass(frozen=True)
class SiteV2:
    """What a v2 site reads besides the records (Requirement 23): the four rounds, the trail, the paths."""

    rounds: tuple[Round2, ...]
    trail: Trail
    paths: Mapping[str, str]  # flag -> repo-relative location, or the words of ``sources.OUTSIDE``
    spot_ref: str
    live: LiveInput | None = None  # the inputs of drill.html; a v2 site that has none has no such page


@dataclass(frozen=True)
class SitePlan:
    title: str
    base_url: str = ""
    repo_url: str | None = None
    drills: tuple[DrillSource, ...] = ()
    hardens: tuple[HardenSource, ...] = ()
    providers: tuple[Provider, ...] = ()
    spot: SpotInput | None = None
    # The Privacy_Record of the build (Requirement 15.13). None keeps the record that is in force.
    privacy: Privacy | None = None
    after_n: int | None = None
    v2: SiteV2 | None = None


@dataclass(frozen=True)
class SiteFiles:
    """name -> UTF-8 bytes, held sorted by name.

    The object owns its mapping: a read-only view of a private copy, with every
    value held as ``bytes``. Changing the argument afterwards (a dict, or a
    ``bytearray`` value) changes nothing here, and ``files`` cannot be edited.
    """

    files: Mapping[str, bytes]

    def __post_init__(self) -> None:
        copy: dict[str, bytes] = {}
        for name in sorted(self.files):
            value = self.files[name]
            if not isinstance(name, str):
                raise TypeError(f"site file name {name!r} is not text")
            if not isinstance(value, (bytes, bytearray, memoryview)):
                raise TypeError(f"site file {name!r} is not bytes")
            copy[name] = bytes(value)
        object.__setattr__(self, "files", MappingProxyType(copy))

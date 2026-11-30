"""``build_site``: the pure step from a ``SitePlan`` to the files of the Site.

No file is read, no clock, environment or process is used. Every read happens before this
function and every write after it. The result is the same bytes for the same plan.

The order inside one build: every Page but ``how.html``; the hash of each file; ``how.html``
with those hashes; the manifest ``rr-site.json`` with the hash of every file including
``how.html``.

A provider (the Guard_Site_Builder) is of kind ``guard``. Each of its cards announces one page
``guard-<n>.html``, and it emits exactly the pages that its own cards announce, one to one: a
page that no card of the same provider announces, a card whose page is not emitted, a name that
another card or page already holds, and any other name is refused. Source metadata reaches the
manifest only as validated hexadecimal digests, a known kind and a redacted location.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from typing import Sequence

from redrabbit.report import drillpage, howpage, index
from redrabbit.report.allow import using
from redrabbit.report.layout import stylesheet
from redrabbit.report.outdir import MANIFEST_FORMAT, MANIFEST_NAME
from redrabbit.report.plan import BuildContext, Card, Provider, SiteFiles, SitePlan, SourceInfo
from redrabbit.report.redact import PATH_TOKEN
from redrabbit.report.shell import (
    HOW_NAME,
    INDEX_NAME,
    STYLESHEET_NAME,
    NavItem,
    check_name,
    render,
)
from redrabbit.report.text import NumberLedger, visible_text

NOJEKYLL_NAME = ".nojekyll"
RESERVED = frozenset({INDEX_NAME, HOW_NAME, STYLESHEET_NAME, MANIFEST_NAME, NOJEKYLL_NAME})

PROVIDER_KIND = "guard"
_PROVIDER_PAGE = re.compile(r"guard-[1-9][0-9]*\.html")
_PAGE_NAME = re.compile(r"([a-z]+)-([1-9][0-9]*)\.html")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SEPARATORS_AND_SPACE = "/\\ \t\r\n\x0b\x0c"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _info(source) -> SourceInfo:
    return SourceInfo(source.kind, source.run_id, source.sha256, source.location, source.name)


def _shown_location(location: str) -> str:
    """The location as the Site shows it: redacted, and ``<path>`` when it is nothing but separators.

    The Redaction already turns any chunk that holds ``/`` or a backslash into ``<path>`` unless it
    is a tracked path, so no spelling of the root (``/``, ``//``, ``/`` beside an invisible
    character or a form feed) comes out as a slash. The last check does not depend on that: a
    location that holds only separators and white space is ``<path>``, and so is one whose
    redacted form does.
    """
    shown = visible_text(location)
    if (location and not location.strip(_SEPARATORS_AND_SPACE)) or (shown and not shown.strip(_SEPARATORS_AND_SPACE)):
        return PATH_TOKEN
    return shown


def _checked_info(info: object, kind: str) -> SourceInfo:
    """``info`` when its metadata can carry no private text: the expected kind, a lower-case
    sha256, its first twelve characters as the Run_Id, and text for the location and name."""
    if not isinstance(info, SourceInfo):
        raise ValueError("a source of the site is not a SourceInfo")
    if info.kind != kind:
        raise ValueError(f"a source of kind {info.kind!r} is given where a {kind} record is expected")
    if not isinstance(info.sha256, str) or _SHA256.fullmatch(info.sha256) is None:
        raise ValueError(f"a {kind} source does not hold a lower-case hexadecimal sha256")
    if info.run_id != info.sha256[:12]:
        raise ValueError(f"the Run_Id of a {kind} source is not the first twelve characters of its sha256")
    if not isinstance(info.location, str) or not isinstance(info.name, str):
        raise ValueError(f"the location and the name of a {kind} source must be text")
    return dataclasses.replace(info, location=_shown_location(info.location))


def _provider_label(kind: str, link_name: str, ledger: NumberLedger) -> str:
    match = _PAGE_NAME.fullmatch(link_name)
    if match is None:
        return kind.capitalize()
    return kind.capitalize() + " " + ledger.count(int(match.group(2)), "position of the provider page")


def _manifest(files: dict[str, bytes], infos: Sequence[SourceInfo]) -> bytes:
    entries = [
        {"bytes": len(data), "name": name, "sha256": _sha256(data)}
        for name, data in sorted(files.items(), key=lambda item: item[0].encode("utf-8"))
    ]
    # Each checked location already holds the redacted, normalized visible text. JSON is not
    # HTML, so the escaping of the Pages does not apply here. Digests are of the input bytes.
    sources = [
        {"kind": i.kind, "location": i.location, "run_id": i.run_id, "sha256": i.sha256} for i in infos
    ]
    document = {"files": entries, "format": MANIFEST_FORMAT, "sources": sources}
    return (json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def build_site(plan: SitePlan) -> SiteFiles:
    """Build every file of the Site from ``plan``. Pure. The Privacy_Record of the plan (or the one in force) is used."""
    if plan.privacy is None:
        return _build_site(plan)
    with using(plan.privacy):
        return _build_site(plan)


def _build_site(plan: SitePlan) -> SiteFiles:
    if plan.hardens:
        raise ValueError("hardener pages are not built yet")
    if plan.spot is not None:
        raise ValueError("the spot page is not built yet")

    ledger = NumberLedger()
    files: dict[str, bytes] = {}
    infos: list[SourceInfo] = []
    cards: list[Card] = []
    nav: list[NavItem] = [NavItem(INDEX_NAME, "Index")]
    taken: set[str] = set(RESERVED)

    def claim(name: str) -> str:
        check_name(name)
        if name in taken:
            raise ValueError(f"the file name {name!r} is used twice")
        taken.add(name)
        return name

    for drill in plan.drills:
        infos.append(_checked_info(_info(drill.source), "drill"))
        cards.append(index.drill_card(drill, ledger, plan.base_url))
        nav.append(NavItem(claim(f"map-{drill.n}.html"), "Map " + ledger.count(drill.n, "position of the --drill argument")))

    announced: list[tuple[Provider, tuple[str, ...]]] = []
    for provider in plan.providers:
        if getattr(provider, "kind", None) != PROVIDER_KIND:
            raise ValueError(f"a provider of the site must be of kind {PROVIDER_KIND!r}")
        infos.extend(_checked_info(info, PROVIDER_KIND) for info in provider.sources())
        names: list[str] = []
        for card in provider.cards(ledger):
            name = card.link_name
            if card.kind != PROVIDER_KIND or not isinstance(name, str) or _PROVIDER_PAGE.fullmatch(name) is None:
                raise ValueError(f"a provider card announces {name!r}, which is not a page guard-<n>.html")
            names.append(claim(name))
            cards.append(card)
            nav.append(NavItem(name, _provider_label(provider.kind, name, ledger)))
        announced.append((provider, tuple(names)))
    nav.append(NavItem(HOW_NAME, "How this was made"))
    nav_items = tuple(nav)
    base_url = plan.base_url

    rendered: dict[str, str] = {}
    rendered[INDEX_NAME] = render(index.build(cards, plan.title, base_url), nav_items, base_url)
    for drill in plan.drills:
        page = drillpage.build(drill.view, drill.record, drill.n, ledger)
        rendered[page.name] = render(page, nav_items, base_url)
    ctx = BuildContext(plan.title, base_url, plan.repo_url, nav_items, ledger)
    for provider, names in announced:
        pages = provider.pages(ctx)
        emitted = set(pages)
        missing, extra = sorted(set(names) - emitted), sorted(emitted - set(names), key=str)
        if missing or extra:
            raise ValueError(
                "a provider must emit exactly the pages that its own cards announce: "
                f"not emitted {missing}, not announced by its cards {extra}"
            )
        for name in names:
            markup = pages[name]
            if not isinstance(markup, str):
                raise ValueError(f"the provider page {name!r} is not text")
            rendered[name] = markup

    for name, markup in rendered.items():
        files[name] = markup.encode("utf-8")
    files[STYLESHEET_NAME] = stylesheet(tuple(len(drill.view.columns) for drill in plan.drills)).encode("utf-8")
    files[NOJEKYLL_NAME] = b""

    hashes = {name: _sha256(data) for name, data in files.items()}
    how = howpage.build(plan.drills, infos, hashes, plan.repo_url, ledger, title=plan.title, base_url=base_url)
    files[HOW_NAME] = render(how, nav_items, base_url).encode("utf-8")
    files[MANIFEST_NAME] = _manifest(files, infos)
    return SiteFiles(files)

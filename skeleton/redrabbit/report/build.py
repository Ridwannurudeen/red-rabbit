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
from dataclasses import replace
from typing import Sequence

from redrabbit.report import cells, drillpage, hardenpage, howpage, index, spotpage
from redrabbit.report.allow import Privacy, commit_digests, current, of_providers, using
from redrabbit.report.layout import stylesheet
from redrabbit.report.outdir import MANIFEST_FORMAT, MANIFEST_NAME
from redrabbit.report.plan import BuildContext, Card, Provider, SiteFiles, SitePlan, SourceInfo
from redrabbit.report.redact import PATH_TOKEN, redact
from redrabbit.report.shell import (
    HOW_NAME,
    INDEX_NAME,
    SPOT_NAME,
    STYLESHEET_NAME,
    NavItem,
    Page,
    check_name,
    render,
)
from redrabbit.report.sources import OUTSIDE
from redrabbit.report.text import NumberLedger, h, pre, visible_text

NOJEKYLL_NAME = ".nojekyll"
RESERVED = frozenset({INDEX_NAME, HOW_NAME, SPOT_NAME, STYLESHEET_NAME, MANIFEST_NAME, NOJEKYLL_NAME})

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


def _spot_how(
    page: Page,
    plan: SitePlan,
    infos: Sequence[SourceInfo],
    ledger: NumberLedger,
    paths: tuple[str, str, str] | None,
) -> Page:
    """Add the spot inputs and their provenance to the how page before it is hashed."""
    command, notes = howpage.rebuild_command(
        infos, ledger, title=plan.title, base_url=plan.base_url, repo_url=plan.repo_url
    )
    drill = next(d for d in plan.drills if d.n == plan.spot.drill_n)
    locations = paths if paths is not None else (drill.source.location, OUTSIDE, OUTSIDE)
    options = (
        ("--spot", "<spot>", locations[0], "the path of the drill record used for Spot the rabbit; its bytes must match the listed drill record."),
        ("--rabbits", "<rabbits>", locations[1], "the path of the Rabbit_Folder whose diffs match that drill record."),
        ("--repo", "<repo>", locations[2], "the path of the working tree containing the drill's base_commit and its unchanged source files."),
    )
    if plan.after_n is not None:
        after = next(d for d in plan.drills if d.n == plan.after_n)
        options += (("--after", "<after>", after.source.location, "the exact after self-drill record listed below."),)
    words = [command]
    placeholders = list(notes)
    for flag, mark, location, note in options:
        if location != OUTSIDE and howpage.shown_exactly(location):
            words.extend((flag, howpage.powershell_literal(location)))
        else:
            words.extend((flag, mark))
            placeholders.append((mark, note))
    command = " ".join(words)
    if redact(command) != command:
        command = words[0] + " " + " ".join(flag + " " + mark for flag, mark, _, _ in options)
        placeholders = list(notes) + [(mark, note) for _, mark, _, note in options]
    out = [
        "<h1>How this was made</h1>",
        "<p>" + h(
            "Gate results come from the listed record files. Spot the rabbit also "
            "shows unchanged code excerpts read from --repo at the drill's base_commit. "
            "Numbers inside those excerpts come from that committed file. The records are listed below."
        ) + "</p>",
        *(["<p>" + h(
            "Coverage was measured separately, as documented in apps/line/exhibit-self/README.md, Results. "
            "The full parser test arm ran at exhibit pin " + index.SELF_PIN + ", "
            "with seed 0. Its line hits were intersected with executable lines using Python trace. "
            "Coverage is not a field of the listed drill records."
        ) + "</p>"] if drill.source.sha256 == index.SELF_DRILL_SHA256 else []),
        *(["<p>" + h(
            "Before record: apps/line/exhibit-self/results-before/drill-record.json. "
            "Before setup commit: " + drill.record.base_commit + ". "
            "After record: apps/line/exhibit-self/results-after/drill-record.json. "
            "After setup commit: " + after.record.base_commit + ". "
            "Both use parser pin " + index.SELF_PIN + " and the same planted changes. "
            "The after setup adds the spec-derived tests in setup-after/, whose source commit and byte digest are in pin.json, after_setup. "
            "Before and after coverage measurements are documented in the exhibit Results and Results after Kiro's tests."
        ) + "</p>"] if plan.after_n is not None else []),
        "<h2>Rebuild it</h2>",
        "<p>" + h(howpage.TEMPLATE_NOTE if placeholders else howpage.EXACT_NOTE) + "</p>",
        pre(command),
        "<p>" + h(howpage.CHECK_NOTE) + "</p>",
        pre(command + " --check"),
    ]
    if placeholders:
        out.extend(("<h3>" + h(howpage.PLACEHOLDERS_HEADING) + "</h3>", "<ul>"))
        out.extend("<li>" + h(mark) + ": " + h(note) + "</li>" for mark, note in placeholders)
        out.append("</ul>")
    out.append(page.body[page.body.index("<h2>The records</h2>"):])
    return replace(page, body="\n".join(out))


def site_privacy(plan: SitePlan) -> Privacy:
    """The Privacy_Record of the build of ``plan``: the one ``build_site`` renders with and the one
    the command gives the Output_Scan (Requirement 15.11 and 15.13).

    It is the plan's record (or the one in force), what the Providers of the plan add
    (``allow.of_providers``: their fixed strings, their generated labels, the digests of their
    Source_Records and their commit ids), and the sha256 and Run_Id of each ``--drill`` and
    ``--harden`` Source_Record, which the build shows and the manifest lists.
    """
    privacy = current() if plan.privacy is None else plan.privacy
    if plan.providers:
        privacy = privacy.merged(of_providers(plan.providers))
    sources = (*(drill.source for drill in plan.drills), *(harden.source for harden in plan.hardens))
    digests = [value for source in sources for value in (source.sha256, source.run_id)]
    if any(source.sha256 in (index.SELF_DRILL_SHA256, index.SELF_AFTER_SHA256) for source in sources):
        digests.append(index.SELF_PIN)  # the how Page names the exhibit pin of these two records
    if plan.v2 is not None:  # the how Page shows the exhibit pins of pin.json and the spot ref
        for commit in (plan.v2.trail.pin, plan.v2.trail.after_setup_commit, plan.v2.spot_ref):
            digests.extend(sorted(commit_digests(commit)))
    return privacy.with_digests(digests)


def build_site(plan: SitePlan, *, spot_paths: tuple[str, str, str] | None = None) -> SiteFiles:
    """Build every file of the Site from ``plan``. Pure. It renders with ``site_privacy(plan)``."""
    with using(site_privacy(plan)):
        try:
            return _build_site(plan, spot_paths=spot_paths)
        except UnicodeEncodeError as exc:
            if exc.encoding != "utf-8":
                raise
            raise ValueError("site text contains an unpaired surrogate") from exc


def _build_site(plan: SitePlan, *, spot_paths: tuple[str, str, str] | None = None) -> SiteFiles:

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

    drills_by_n = {drill.n: drill for drill in plan.drills}
    after = drills_by_n.get(plan.after_n)
    if plan.after_n is not None and (
        after is None or after.source.sha256 != index.SELF_AFTER_SHA256 or plan.spot is None
        or plan.spot.drill_n not in drills_by_n
        or drills_by_n[plan.spot.drill_n].source.sha256 != index.SELF_DRILL_SHA256
    ):
        raise ValueError("after comparison requires the exact before and after self-drill records and before Spot")
    for harden in plan.hardens:
        infos.append(_checked_info(_info(harden.source), "harden"))
        if harden.drill_n is not None and harden.drill_n not in drills_by_n:
            raise ValueError(f"the hardener record {harden.n} names a drill that the plan does not hold")
        if harden.drill_n is not None and drills_by_n[harden.drill_n].source.sha256 != harden.view.record_sha256:
            raise ValueError(f"the hardener record {harden.n} does not match the drill record sha256")
        cards.append(index.harden_card(harden, ledger))
        nav.append(NavItem(claim(f"harden-{harden.n}.html"),
                           "Hardener " + ledger.count(harden.n, "position of the --harden argument")))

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
    if plan.spot is not None:
        if plan.spot.drill_n not in drills_by_n:
            raise ValueError("the spot page names a drill that the plan does not hold")
        nav.append(NavItem(SPOT_NAME, "Spot the rabbit"))
    nav.append(NavItem(HOW_NAME, "How this was made"))
    nav_items = tuple(nav)
    base_url = plan.base_url

    rendered: dict[str, str] = {}
    feature = drills_by_n[plan.spot.drill_n] if plan.spot is not None else None
    rendered[INDEX_NAME] = render(index.build(
        cards, plan.title, base_url, spot=plan.spot is not None,
        feature=feature, ledger=ledger, after=after,
    ), nav_items, base_url)
    for drill in plan.drills:
        page = drillpage.build(drill.view, drill.record, drill.n, ledger,
                               real_bugs=cells.real_bug_signoffs(drill.source.data))
        rendered[page.name] = render(page, nav_items, base_url)
    for harden in plan.hardens:
        page = hardenpage.build(harden, drills_by_n.get(harden.drill_n) if harden.drill_n is not None else None,
                                base_url, ledger)
        rendered[page.name] = render(page, nav_items, base_url)
    if plan.spot is not None:
        page = spotpage.build(plan.spot, drills_by_n[plan.spot.drill_n], ledger, base_url=base_url)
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
    finding_bars = ()
    if feature is not None and feature.source.sha256 == index.SELF_DRILL_SHA256:
        promises = {rabbit.promise_id for rabbit in feature.record.rabbits}
        caught = {rabbit.promise_id for rabbit in feature.record.rabbits
                  if feature.record.answers[(rabbit.rabbit_id, "full", 0)].verdict == "CAUGHT"}
        finding_bars = (index.SELF_COVERAGE_LINES, (len(caught), len(promises)))
    files[STYLESHEET_NAME] = stylesheet(
        tuple(len(drill.view.columns) for drill in plan.drills), guard=bool(plan.providers), finding_bars=finding_bars,
    ).encode("utf-8")
    files[NOJEKYLL_NAME] = b""

    hashes = {name: _sha256(data) for name, data in files.items()}
    # The hashes of the files are digests that the site computes itself; the how Page lists them.
    with using(current().with_digests(hashes.values())):
        how = howpage.build(plan.drills, infos, hashes, plan.repo_url, ledger, title=plan.title, base_url=base_url)
        if plan.spot is not None:
            how = _spot_how(how, plan, infos, ledger, spot_paths)
        files[HOW_NAME] = render(how, nav_items, base_url).encode("utf-8")
    files[MANIFEST_NAME] = _manifest(files, infos)
    return SiteFiles(files)

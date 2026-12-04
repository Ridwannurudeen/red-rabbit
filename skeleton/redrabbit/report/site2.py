"""``build_site2``: the pure step from a ``SitePlan`` with ``plan.v2`` to the files of a v2 Site.

Like ``build.build_site`` it reads no file and uses no clock, environment or process. The pages
are ``index.html`` (Play), ``line.html``, ``guard.html`` (when a guard pair is given),
``cachetools.html`` and ``how.html``, then ``rr.css``, ``.nojekyll`` and the manifest ``rr-site.json``.
Links are bare file names. The order is as in v1: every Page but ``how.html``, the hash of each file,
``how.html`` with those hashes, the manifest.
"""

from __future__ import annotations

from typing import Mapping

from redrabbit.report import ctpage, facts as facts_mod, howpage2, layout2, linepage, livepage, play
from redrabbit.report.rounds import SEED
from redrabbit.report.allow import current, using
from redrabbit.report.build import (
    NOJEKYLL_NAME,
    PROVIDER_KIND,
    _checked_info,
    _info,
    _manifest,
    _sha256,
    site_privacy,
)
from redrabbit.report.exhibit import roles
from redrabbit.report.logo import FAVICON_NAME, LOGO_BYTES
from redrabbit.report.outdir import MANIFEST_NAME
from redrabbit.report.plan import BuildContext, SiteFiles, SitePlan, SourceInfo
from redrabbit.report.drillscript import DRILL_SCRIPT
from redrabbit.report.playscript import PLAY_SCRIPT
from redrabbit.report.shell import (
    CACHETOOLS_NAME,
    DRILL_NAME,
    GUARD_NAME,
    HOW_NAME,
    INDEX_NAME,
    LINE_NAME,
    STYLESHEET_NAME,
    NavItem,
    footer_v2,
    render_v2,
    status_pill,
)
from redrabbit.report.text import NumberLedger, h
from redrabbit.report.ui import DOT

NAV_LABELS = (
    (INDEX_NAME, "Play"),
    (LINE_NAME, "Line"),
    (DRILL_NAME, "Drill it"),
    (GUARD_NAME, "Guard Drill"),
    (CACHETOOLS_NAME, "cachetools"),
    (HOW_NAME, "How it's made"),
)
PAGES = frozenset(name for name, _ in NAV_LABELS)
FOOTER_1 = "Built from"
FOOTER_2 = "committed records"
STATUS_1 = "Reviewer"
STATUS_2 = "of"
STATUS_3 = "caught"


def site_scripts(plan: SitePlan) -> Mapping[str, str]:
    """The inline script of each Page that has one: the Play page and what the providers name."""
    scripts = {INDEX_NAME: PLAY_SCRIPT, LINE_NAME: linepage.LINE_SCRIPT}
    if plan.v2 is not None and plan.v2.live is not None:
        scripts[DRILL_NAME] = DRILL_SCRIPT
    for provider in plan.providers:
        named = getattr(provider, "scripts", None)
        if callable(named):
            scripts.update(named())
    return scripts


def build_site2(plan: SitePlan) -> SiteFiles:
    """Build every file of the v2 Site from ``plan``. Pure. It renders with ``site_privacy(plan)``."""
    if plan.v2 is None:
        raise ValueError("a v2 site needs plan.v2")
    with using(site_privacy(plan)):
        return _build(plan)


def _build(plan: SitePlan) -> SiteFiles:
    assert plan.v2 is not None
    v2 = plan.v2
    ledger = NumberLedger()
    exhibit = roles(plan.drills)
    facts = facts_mod.read(exhibit)
    infos: list[SourceInfo] = [_checked_info(_info(d.source), "drill") for d in plan.drills]
    guard_cards = []
    guard_provider = None
    for provider in plan.providers:
        if getattr(provider, "kind", None) != PROVIDER_KIND:
            raise ValueError(f"a provider of the site must be of kind {PROVIDER_KIND!r}")
        if guard_provider is not None:
            raise ValueError("a v2 site holds one guard provider")
        guard_provider = provider
        infos.extend(_checked_info(info, PROVIDER_KIND) for info in provider.sources())
        guard_cards = list(provider.cards(ledger))
        if len(guard_cards) != 1 or guard_cards[0].link_name != GUARD_NAME:
            raise ValueError(f"the guard provider must announce one page {GUARD_NAME}")
    nav = tuple(NavItem(name, label) for name, label in NAV_LABELS
                if (guard_provider is not None or name != GUARD_NAME) and (v2.live is not None or name != DRILL_NAME))
    proofs = [(linepage.card(exhibit, facts, ledger), LINE_NAME)]
    if guard_provider is not None:
        proofs.append((guard_cards[0], GUARD_NAME))
    proofs.append((ctpage.card(exhibit, ledger), CACHETOOLS_NAME))

    rendered: dict[str, str] = {}
    repo_url = plan.repo_url
    footer = footer_v2(h(FOOTER_1) + " " + ledger.count(len(infos), "committed records of the footer") + " " + h(FOOTER_2)
                       + DOT + h("Seed") + " " + ledger.count(SEED, "seed of the footer"))
    status = status_pill(h(STATUS_1) + " " + ledger.count(facts.reviewer_caught, "promises the reviewer caught, status pill")
                         + " " + h(STATUS_2) + " " + ledger.count(facts.promises, "promises drilled, status pill") + " " + h(STATUS_3))
    after_line = (GUARD_NAME, "Next dossier: Guard Drill \u2192") if guard_provider is not None else (
        CACHETOOLS_NAME, "Next dossier: cachetools \u2192")
    rendered[INDEX_NAME] = render_v2(play.build(exhibit, facts, v2.rounds, ledger, proofs, records=len(infos)), nav, repo_url, footer, status)
    rendered[LINE_NAME] = render_v2(linepage.build(exhibit, facts, ledger, after_line), nav, repo_url, footer, status)
    if v2.live is not None:
        rendered[DRILL_NAME] = render_v2(livepage.build(exhibit, v2.live, ledger), nav, repo_url, footer, status)
    rendered[CACHETOOLS_NAME] = render_v2(ctpage.build(exhibit, ledger, (HOW_NAME, "Next: how it's made \u2192")), nav, repo_url, footer, status)
    if guard_provider is not None:
        ctx = BuildContext(plan.title, "", repo_url, nav, ledger, v2=True, footer=footer, status=status)
        pages = guard_provider.pages(ctx)
        if set(pages) != {GUARD_NAME}:
            raise ValueError(f"the guard provider must emit exactly {GUARD_NAME}")
        if not isinstance(pages[GUARD_NAME], str):
            raise ValueError("the provider page is not text")
        rendered[GUARD_NAME] = pages[GUARD_NAME]

    files: dict[str, bytes] = {name: markup.encode("utf-8") for name, markup in rendered.items()}
    files[STYLESHEET_NAME] = layout2.stylesheet(play.bar_specs(facts)).encode("utf-8")
    files[FAVICON_NAME] = LOGO_BYTES
    files[NOJEKYLL_NAME] = b""
    hashes = {name: _sha256(data) for name, data in files.items()}
    with using(current().with_digests(hashes.values())):
        guard_commits = tuple(guard_provider.commits()) if guard_provider is not None and callable(
            getattr(guard_provider, "commits", None)) else ()
        how = howpage2.build(exhibit, v2.trail, infos, hashes, repo_url, ledger, title=plan.title,
                             paths=v2.paths, spot_ref=v2.spot_ref, guard_commits=guard_commits)
        files[HOW_NAME] = render_v2(how, nav, repo_url, footer, status).encode("utf-8")
    files[MANIFEST_NAME] = _manifest(files, infos)
    return SiteFiles(files)

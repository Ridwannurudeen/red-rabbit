"""The page frame of the Site: one place that writes the head, the landmarks and the CSP.

The shell writes no ``<h1>`` (the Page body holds the one), no ``<base>``, and no
external style or script. Links to Site files are file names, or a Base_Url
followed by a file name. The only absolute URL the Site may hold is the README
link built by ``readme_url`` from a validated Repo_Url (design D17).
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from typing import Sequence

from redrabbit.report.logo import FAVICON_LINK
from redrabbit.report.text import h

STYLESHEET_NAME = "rr.css"
INDEX_NAME = "index.html"
HOW_NAME = "how.html"
SPOT_NAME = "spot.html"  # the Page of a v1 site that may carry the inline script
GUARD_NAME = "guard.html"
LINE_NAME = "line.html"
CACHETOOLS_NAME = "cachetools.html"
DRILL_NAME = "drill.html"  # the live drill page: the one page whose policy adds connect-src 'self'
# The Pages that may carry one inline script: the v1 spot Page and, in a v2 site (Requirement 23.5 as
# amended by 24.10), the Play Page, the Line Page and the Guard Page.
SCRIPT_PAGES = frozenset({SPOT_NAME, INDEX_NAME, LINE_NAME, GUARD_NAME, DRILL_NAME})

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_FRAGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_BASE_URL_RE = re.compile(r"/[A-Za-z0-9._~/-]*")
_REPO_URL_RE = re.compile(r"https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_README_SUFFIX = "/blob/main/README.md"

_CSP_BASE = "default-src 'none'; style-src 'self' file:; base-uri 'none'; form-action 'none'"
# A v2 page shows the logo: the favicon file and the data: image of the brand mark.
_CSP_IMAGES = "; img-src 'self' data:"


@dataclass(frozen=True)
class NavItem:
    """One link of the header navigation: a Site file name and a fixed label (plain text)."""

    name: str
    label: str


@dataclass(frozen=True)
class Page:
    name: str  # file name, e.g. "map-1.html"
    title: str  # already h()-escaped text
    body: str  # markup built by the page modules
    script: str | None = None  # the one inline script, spot.html only (render refuses it elsewhere)
    skip_to_map: bool = False
    connect_self: bool = False  # the page posts to its own origin: its policy adds connect-src 'self' (drill.html only)


def check_base_url(base_url: str) -> str:
    """Return ``base_url`` when it is empty or a local path prefix; raise ValueError otherwise.

    A local prefix is ``/`` or a path that starts with one ``/``, ends with ``/`` and
    uses only ``A-Z a-z 0-9 . _ ~ - /``. It never starts with ``//``, so it is never
    protocol-relative (``//host/`` names an authority). A doubled slash inside the path
    (``/a//b/``) is the same origin and is accepted.
    """
    if base_url == "":
        return base_url
    if (
        _BASE_URL_RE.fullmatch(base_url) is None
        or not base_url.endswith("/")
        or base_url.startswith("//")
    ):
        raise ValueError(f"base url {base_url!r} is not a local path prefix")
    return base_url


def check_name(name: str) -> str:
    """Return ``name`` when it is one flat file name; raise ValueError otherwise."""
    if _NAME_RE.fullmatch(name) is None or ".." in name:
        raise ValueError(f"file name {name!r} is not a flat Site file name")
    return name


def link(base_url: str, name: str, fragment: str = "") -> str:
    """The href of a Site file: ``<Base_Url><name>`` with an optional ``#<fragment>``."""
    href = check_base_url(base_url) + check_name(name)
    if fragment:
        if _FRAGMENT_RE.fullmatch(fragment) is None:
            raise ValueError(f"fragment {fragment!r} is not a fixed anchor id")
        href += "#" + fragment
    return href


def readme_url(repo_url: str) -> str:
    """The one approved absolute link: ``<Repo_Url>/blob/main/README.md``.

    ``repo_url`` must be exactly ``https://github.com/<owner>/<repository>``.
    """
    if _REPO_URL_RE.fullmatch(repo_url) is None:
        raise ValueError(f"repo url {repo_url!r} is not https://github.com/<owner>/<repository>")
    return repo_url + _README_SUFFIX


def script_source(script: str) -> str:
    """The CSP source ``'sha256-<base64>'`` of the exact UTF-8 bytes of ``script``."""
    digest = hashlib.sha256(script.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def csp(script: str | None = None, connect_self: bool = False, images: bool = False) -> str:
    """The Content-Security-Policy text. ``script-src`` appears only with a script.

    ``connect_self`` adds ``connect-src 'self'``, for the one page that posts to its own origin."""
    if connect_self and script is None:
        raise ValueError("connect-src is for a page that holds the inline script")
    base = _CSP_BASE + _CSP_IMAGES if images else _CSP_BASE
    text = base if script is None else base + "; script-src " + script_source(script)
    return text + "; connect-src 'self'" if connect_self else text


REPO_LABEL = "Repo"
ARROW = "\u2192"  # the Stylesheet turns it to read as an outward arrow


FOOTER_LINKS = (("How it's made", ""), ("Verify with --check", "rebuild"))


def footer_v2(colophon: str) -> str:
    """The footer of a v3 page (Requirement 24.4): the colophon (markup with ledgered counts) and two links."""
    links = " ".join('<a href="' + link("", HOW_NAME, fragment) + '">' + h(label) + "</a>" for label, fragment in FOOTER_LINKS)
    return '<p class="rr-colophon">' + colophon + '</p><p class="rr-foot-links">' + links + "</p>"


def status_pill(text: str) -> str:
    """The status pill beside the wordmark (Requirement 28.2): a red dot and ``text``, markup the caller made."""
    return '<span class="rr-status"><span class="rr-status-dot" aria-hidden="true"></span>' + text + "</span>"


def render_v2(page: Page, nav: Sequence[NavItem], repo_url: str | None, footer: str | None = None,
              status: str | None = None) -> str:
    """The whole HTML document of ``page`` in the frame of a v2 site (links are bare file names).

    The header holds the brand, one link for each ``NavItem`` and, last, the one absolute anchor
    of the Site: ``Repo``, whose only attribute is the ``href`` that equals ``repo_url``. A skip
    link leads to ``<main id="main">``; ``footer`` is the colophon markup of ``footer_v2``;
    ``status`` is the markup of ``status_pill``, written beside the brand when given.
    """
    check_name(page.name)
    if page.script is not None:
        if page.name not in SCRIPT_PAGES:
            raise ValueError(f"only {sorted(SCRIPT_PAGES)} may carry the inline script, not {page.name}")
        if "</script" in page.script.lower():
            raise ValueError("the inline script holds a closing script tag")
    if page.connect_self and page.name != DRILL_NAME:
        raise ValueError(f"only {DRILL_NAME} may add connect-src, not {page.name}")
    items = [
        '<a href="' + link("", item.name) + '"' + (' aria-current="page"' if item.name == page.name else "")
        + ">" + h(item.label) + "</a>"
        for item in nav
    ]
    if repo_url is not None:
        readme_url(repo_url)  # the Repo_Url is validated before it is written
        items.append(
            '<a href="' + repo_url + '">' + h(REPO_LABEL)
            + '<span class="rr-ext" aria-hidden="true"> ' + ARROW + "</span></a>"
        )
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="color-scheme" content="dark">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="' + csp(page.script, page.connect_self, images=True) + '">',
        "<title>" + page.title + "</title>",
        '<link rel="stylesheet" href="' + link("", STYLESHEET_NAME) + '">',
        FAVICON_LINK,
        "</head>",
        "<body>",
        '<a class="rr-skip" href="' + link("", page.name, "main") + '">' + h("Skip to main content") + "</a>",
        '<header class="rr-top"><div class="rr-wrap rr-top-in">',
        '<a class="rr-brand" href="' + link("", INDEX_NAME) + '"><span class="rr-mark" aria-hidden="true"></span>'
        '<span class="rr-brand-text">' + h("Red Rabbit") + "</span></a>",
        *([status] if status is not None else []),
        '<nav class="rr-nav" aria-label="Site">',
        *items,
        "</nav>",
        "</div></header>",
        '<main id="main" class="rr-wrap">',
        page.body,
        "</main>",
        '<footer class="rr-foot"><div class="rr-wrap rr-foot-in">',
        footer if footer is not None else "<p>" + h("This page is built from stored records.") + ' <a href="'
        + link("", HOW_NAME) + '">' + h("How it's made") + "</a></p>",
        "</div></footer>",
    ]
    if page.script is not None:
        # Byte for byte between the tags: no newline or indentation is added.
        lines.append("<script>" + page.script + "</script>")
    lines.extend(["</body>", "</html>"])
    return "\n".join(lines) + "\n"


def render(page: Page, nav: Sequence[NavItem], base_url: str) -> str:
    """The whole HTML document of ``page``."""
    check_name(page.name)
    if page.script is not None:
        if page.name != SPOT_NAME:
            raise ValueError(f"only {SPOT_NAME} may carry the inline script, not {page.name}")
        if "</script" in page.script.lower():
            raise ValueError("the inline script holds a closing script tag")
    items = "\n".join(
        '<a href="'
        + link(base_url, item.name)
        + '"'
        + (' aria-current="page"' if item.name == page.name else "")
        + ">"
        + h(item.label)
        + "</a>"
        for item in nav
    )
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="color-scheme" content="light dark">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="' + csp(page.script) + '">',
        "<title>" + page.title + "</title>",
        '<link rel="stylesheet" href="' + link(base_url, STYLESHEET_NAME) + '">',
        "</head>",
        "<body>",
        *(['<a class="rr-skip" href="#map">Skip to Map</a>'] if page.skip_to_map else []),
        "<header>",
        '<p class="rr-site">Red Rabbit</p>',
        '<nav class="rr-nav" aria-label="Site">',
        items,
        "</nav>",
        "</header>",
        "<main>",
        page.body,
        "</main>",
        "<footer>",
        '<p>This page is built from stored records. <a href="'
        + link(base_url, HOW_NAME)
        + '">How this was made</a></p>',
        "</footer>",
    ]
    if page.script is not None:
        # Byte for byte between the tags: no newline or indentation is added.
        lines.append("<script>" + page.script + "</script>")
    lines.extend(["</body>", "</html>"])
    return "\n".join(lines) + "\n"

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

from redrabbit.report.text import h

STYLESHEET_NAME = "rr.css"
INDEX_NAME = "index.html"
HOW_NAME = "how.html"
SPOT_NAME = "spot.html"  # the one Page that may carry the inline script

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_FRAGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_BASE_URL_RE = re.compile(r"/[A-Za-z0-9._~/-]*")
_REPO_URL_RE = re.compile(r"https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_README_SUFFIX = "/blob/main/README.md"

_CSP_BASE = "default-src 'none'; style-src 'self' file:; base-uri 'none'; form-action 'none'"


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


def csp(script: str | None = None) -> str:
    """The Content-Security-Policy text. ``script-src`` appears only with a script."""
    if script is None:
        return _CSP_BASE
    return _CSP_BASE + "; script-src " + script_source(script)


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

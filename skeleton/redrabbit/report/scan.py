"""The Output_Scan: a pure check of the generated files for forbidden constructs.

``violations(files)`` reads ``name -> bytes`` and returns one ``Violation`` for each
(file, construct) pair found. It reads nothing else and writes nothing. The
command runs it before the write and fails closed (design D13).

A Page is read with the standard-library HTML tokenizer, so an element, an
attribute and a text node are what a browser would read: a ``>`` inside a quoted
attribute does not end a tag. Rules (design "Build, manifest and scan",
Requirement 14.4, 14.5, 15.8):

* ``<script`` is allowed only as the one inline script of ``spot.html``, byte for
  byte equal to ``redrabbit.report.spotpage.SPOT_SCRIPT``. That module is looked
  up lazily. While it does not exist, no script is allowed anywhere.
* ``http://`` and ``https://`` are allowed only as the ``href`` of the one README
  anchor of ``how.html``: an ``<a>`` whose only attribute is the ``href`` that
  ``shell.readme_url`` builds from a valid Repo_Url. A second anchor, the same
  anchor on another Page, or the URL anywhere else is a violation.
* The Base_Url of the site is the ``base_url`` that the caller gives (the command
  gives the validated ``--base-url``). Without one, it is the prefix that the
  Stylesheet link of every Page uses, when they all use one valid prefix, and
  nothing otherwise. A prefix that is not a valid Base_Url allows nothing.
* The only ``<link>`` is the Stylesheet link: exactly ``rel="stylesheet"`` and the
  ``href`` ``<Base_Url>rr.css``.
* Every private pattern of ``redact.PATTERNS`` is reported in the decoded text of a
  Page (text nodes, comments and ``<style>`` bodies) and in every decoded attribute
  name and value, after ``html.parser`` has decoded its character references. Three
  values are exempt, and only in their own element and attribute: the ``href`` of an
  ``<a>`` that is ``<Base_Url><page>`` or ``<Base_Url><page>#<id>`` for a Page of the
  site and an id that this Page holds, the ``href`` of the exact Stylesheet link, and
  the ``href`` of the one README anchor of ``how.html``. Every other attribute of such
  an element is read as usual.
* The ``file_url``, ``win_drive`` and ``unc`` patterns are also reported in the raw
  text of a Page, and every private pattern in the whole text of every other file
  (the Stylesheet, ``.nojekyll``).
* A JSON file (the manifest ``rr-site.json``) is read as JSON: every key and every
  string value, after its escapes are decoded (``\\u0040`` is ``@``, ``\\/`` is
  ``/``), is checked for every private pattern, for ``http://``, ``https://``,
  ``file://``, ``javascript:`` and ``<script``; its raw text is checked for those
  URL constructs and ``<script`` as well. A JSON file that does not parse is a
  violation, and its raw text is then checked for every private pattern. The README
  exception does not apply to it.
"""

from __future__ import annotations

import importlib
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Iterator, Mapping, Sequence

from redrabbit.report.outdir import NAME_RE
from redrabbit.report.redact import PATTERNS
from redrabbit.report.shell import (
    HOW_NAME,
    SPOT_NAME,
    STYLESHEET_NAME,
    check_base_url,
    link,
    readme_url,
)

SPOT_PAGE_NAME = SPOT_NAME

_ELEMENTS = ("iframe", "object", "embed", "img", "form", "base")
_COLOUR_RES = (
    re.compile(r"#[0-9a-fA-F]{3,8}(?![0-9A-Za-z_-])"),
    re.compile(r"(?i)\b(?:rgba?|hsla?)\s*\("),
)
# A browser drops these inside a URL attribute, so ``java<TAB>script:`` is a script URL.
_URL_NOISE_RE = re.compile(r"[\t\n\r\x00]")
_URL_CONSTRUCTS = ("http://", "https://", "file://", "javascript:")

_ANYWHERE = ("file_url", "win_drive", "unc")
_TEXT_ONLY = ("posix_abs", "tilde", "email")
_BY_NAME = {p.name: p for p in PATTERNS}
_TEXT_NAMES = _TEXT_ONLY + tuple(p.name for p in PATTERNS if p.name.startswith("credits_"))
_PRIVATE_NAMES = _ANYWHERE + _TEXT_NAMES  # every pattern that names Private_Text

_CSS_CONSTRUCTS = ("attr(", "@import", "@font-face", "url(")


def _private(text: str, names: Sequence[str] = _PRIVATE_NAMES) -> set[str]:
    """The names of the private patterns of ``names`` that ``text`` holds."""
    return {name for name in names if _BY_NAME[name].regex.search(text)}


class _Pairs(list):
    """The (key, value) pairs of one JSON object, duplicates kept, so no string is lost."""


def _json_strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, _Pairs):
        for key, item in value:
            yield key
            yield from _json_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _json_strings(item)


def _json_constructs(text: str) -> set[str]:
    """What the decoded strings of a JSON document hold; ``invalid json`` when it does not parse."""
    try:
        document = json.loads(text, object_pairs_hook=_Pairs)
    except (ValueError, RecursionError):
        return {"invalid json"}
    found: set[str] = set()
    for string in _json_strings(document):
        found |= _private(string)
        found |= _url_constructs(string, attribute=False)
        if "<script" in string.lower():
            found.add("<script")
    return found


@dataclass(frozen=True)
class Violation:
    file: str
    construct: str

    def __str__(self) -> str:
        return f"{self.file}: {self.construct}"


def _spot_script() -> str | None:
    """SPOT_SCRIPT when the spot page module exists, else None (no script allowed)."""
    try:
        module = importlib.import_module("redrabbit.report.spotpage")
    except ImportError:
        return None
    value = getattr(module, "SPOT_SCRIPT", None)
    return value if isinstance(value, str) and value else None


def _stylesheet_link_ok(attrs: Sequence[tuple[str, str | None]], expected_href: str | None) -> bool:
    """The one allowed ``<link>``: exactly ``rel="stylesheet"`` and the ``href`` ``<Base_Url>rr.css``."""
    if expected_href is None or len(attrs) != 2:
        return False
    values = dict(attrs)
    return set(values) == {"rel", "href"} and values["rel"] == "stylesheet" and values["href"] == expected_href


def _stylesheet_prefix(attrs: Sequence[tuple[str, str | None]]) -> str | None:
    """The valid Base_Url prefix of a link of the Stylesheet form (``rel`` and ``href`` only), else None."""
    values = dict(attrs)
    href = values.get("href") or ""
    if len(attrs) != 2 or set(values) != {"rel", "href"} or values["rel"] != "stylesheet":
        return None
    if not href.endswith(STYLESHEET_NAME):
        return None
    try:
        return check_base_url(href[: -len(STYLESHEET_NAME)])
    except ValueError:
        return None


class _Outline(HTMLParser):
    """The ids of one Page and the prefixes of its Stylesheet links, read before the scan."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.prefixes: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for key, value in attrs:
            if key == "id" and value:
                self.ids.add(value)
        if tag == "link":
            prefix = _stylesheet_prefix(attrs)
            if prefix is not None:
                self.prefixes.add(prefix)


def _outline(text: str) -> _Outline:
    outline = _Outline()
    outline.feed(text)
    outline.close()
    return outline


def _site_prefix(outlines: Mapping[str, _Outline], given: str | None) -> str | None:
    """The trusted Base_Url of the site: ``given`` when the caller gives one, else the one prefix
    that the Stylesheet links of the Pages use, else the empty prefix. None allows no link."""
    if given is not None:
        try:
            return check_base_url(given)
        except ValueError:
            return None
    used = set().union(*(o.prefixes for o in outlines.values())) if outlines else set()
    return used.pop() if len(used) == 1 else ""


def _site_links(prefix: str | None, outlines: Mapping[str, _Outline]) -> frozenset[str]:
    """Every href that the shell writes for a link to a Page of the site, with or without an id."""
    if prefix is None:
        return frozenset()
    found: set[str] = set()
    for page, outline in outlines.items():
        if NAME_RE.fullmatch(page) is None:
            continue
        found.add(link(prefix, page))
        for anchor in outline.ids:
            try:
                found.add(link(prefix, page, anchor))
            except ValueError:
                continue
    return frozenset(found)


def _url_constructs(value: str, *, attribute: bool) -> set[str]:
    """The URL constructs that ``value`` holds once its entities are decoded."""
    if attribute:
        value = _URL_NOISE_RE.sub("", value).lstrip("\x00 \t\n\r\x0c")
    lowered = value.lower()
    return {construct for construct in _URL_CONSTRUCTS if construct in lowered}


class _PageScan(HTMLParser):
    """Collects the constructs of one Page from the tokens of the HTML tokenizer."""

    def __init__(self, readme_href: str | None, site_links: frozenset[str], stylesheet_href: str | None) -> None:
        super().__init__(convert_charrefs=True)
        self.found: set[str] = set()
        self.readme_anchors = 0  # README anchors accepted so far (at most one)
        self._readme_href = readme_href
        self._site_links = site_links
        self._stylesheet_href = stylesheet_href
        self._in_style = False

    # -- tokens -----------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _ELEMENTS:
            self.found.add(f"<{tag}>")
        if tag == "script":
            self.found.add("<script")
        if tag == "style":
            self._in_style = True
        stylesheet = tag == "link" and _stylesheet_link_ok(attrs, self._stylesheet_href)
        if tag == "link" and not stylesheet:
            self.found.add("<link>")
        readme = (
            tag == "a"
            and self._readme_href is not None
            and self.readme_anchors == 0
            and attrs == [("href", self._readme_href)]
        )
        if readme:
            self.readme_anchors += 1
        for key, value in attrs:
            text = value or ""
            if tag == "meta" and key == "http-equiv" and text.strip().lower().startswith("refresh"):
                self.found.add("meta http-equiv=refresh")
            if key.startswith("on") and len(key) > 2:
                self.found.add("on...= attribute")
            if key == "style":
                self.found.add("style= attribute")
            if key.startswith("data-"):
                self.found.add("data-* attribute")
            if any(regex.search(key) or regex.search(text) for regex in _COLOUR_RES):
                self.found.add("colour literal")
            if not (readme and key == "href"):
                self.found |= _url_constructs(text, attribute=True)
            # The sanctioned links of the site, each in its own element and attribute only.
            exempt = key == "href" and (
                readme or stylesheet or (tag == "a" and text in self._site_links)
            )
            self.found |= _private(key)
            if not exempt:
                self.found |= _private(text)

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style = False

    def handle_data(self, data: str) -> None:
        if self._in_style and any(regex.search(data) for regex in _COLOUR_RES):
            self.found.add("colour literal")
        self._text(data)

    def handle_comment(self, data: str) -> None:
        self._text(data)

    def handle_decl(self, decl: str) -> None:
        if decl.split() and [part.lower() for part in decl.split()] != ["doctype", "html"]:
            self.found.add("declaration")

    def unknown_decl(self, data: str) -> None:
        self.found.add("declaration")

    def handle_pi(self, data: str) -> None:
        self.found.add("processing instruction")

    # -- text -------------------------------------------------------------

    def _text(self, text: str) -> None:
        self.found |= _private(text)
        self.found |= _url_constructs(text, attribute=False)


def violations(
    files: Mapping[str, bytes], repo_url: str | None = None, *, base_url: str | None = None
) -> list[Violation]:
    """Every forbidden construct of ``files``, sorted by file name then construct.

    ``repo_url`` is the validated Repo_Url. It allows exactly one construct: the one
    ``<a href=...>`` to the README that ``shell.readme_url`` builds from it, on
    ``how.html``. A value that is not a valid Repo_Url allows nothing. ``base_url`` is
    the validated Base_Url of the build; without it the Base_Url is read from the
    Stylesheet links of the Pages (see the module notes). A value that is not a valid
    Base_Url allows no link.
    """
    readme_href: str | None = None
    if repo_url is not None:
        try:
            readme_href = readme_url(repo_url)
        except ValueError:
            readme_href = None
    spot_script = _spot_script()

    def decoded(name: str) -> str:
        text = files[name].decode("utf-8", errors="replace")
        if name == SPOT_PAGE_NAME and spot_script is not None:
            allowed = "<script>" + spot_script + "</script>"
            if text.count(allowed) == 1:
                text = text.replace(allowed, "")  # the allowed script is not a violation
        return text

    outlines = {name: _outline(decoded(name)) for name in sorted(files) if name.endswith(".html")}
    prefix = _site_prefix(outlines, base_url)
    site_links = _site_links(prefix, outlines)
    stylesheet_href = None if prefix is None else prefix + STYLESHEET_NAME
    result: list[Violation] = []
    for name in sorted(files):
        data = files[name]
        found: set[str] = set()
        if data.startswith(b"\xef\xbb\xbf"):
            found.add("byte order mark")
        if b"\r" in data:
            found.add("carriage return")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            found.add("invalid utf-8")
            text = data.decode("utf-8", errors="replace")
        is_page = name.endswith(".html")

        # The one inline script of the spot Page, byte for byte.
        if is_page and name == SPOT_PAGE_NAME and spot_script is not None:
            allowed = "<script>" + spot_script + "</script>"
            if text.count(allowed) == 1:
                text = text.replace(allowed, "")  # the allowed script is not a violation

        if "<script" in text.lower():
            found.add("<script")  # every file, after the one allowed script is removed

        raw = text
        if is_page:
            scanner = _PageScan(readme_href if name == HOW_NAME else None, site_links, stylesheet_href)
            scanner.feed(text)
            scanner.close()
            found |= scanner.found
            if scanner.readme_anchors == 1 and readme_href is not None:
                # The one accepted anchor holds the URL once; any other copy stays visible.
                raw = text.replace(readme_href, "", 1)
        lowered = raw.lower()
        for construct in _URL_CONSTRUCTS:
            if construct in lowered:
                found.add(construct)
        if name.endswith(".json"):
            # JSON writes a backslash as two, so its raw text can look like a UNC path that the
            # value is not. Every decoded key and string is read instead, with every private
            # pattern; a file that does not parse is a violation and is read as raw text too.
            decoded = _json_constructs(text)
            found |= decoded
            if "invalid json" in decoded:
                found |= _private(text)
        else:
            found |= _private(text, _ANYWHERE)
            if not is_page:
                # The Stylesheet and .nojekyll have no fixed href that looks like a path, so
                # every private pattern counts in their whole text (Requirement 14.5, 15.8).
                found |= _private(text, _TEXT_NAMES)
        if name == STYLESHEET_NAME:
            lowered_css = text.lower()
            for construct in _CSS_CONSTRUCTS:
                if construct in lowered_css:
                    found.add(construct)
        result.extend(Violation(name, construct) for construct in sorted(found))
    return result
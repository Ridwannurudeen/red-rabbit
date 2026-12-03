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
* Privacy (Requirement 15.8) is three assertions, each on its own, and none reads the output of
  the Redaction. (a) ``unlisted text``: every character of the decoded text of a file is printable
  ASCII, white space, one of the four symbols, U+FFFD or a visible character of the Site_Builder's
  own strings, every atom of it is allowed by ``Privacy.scan_allowed`` (a hexadecimal token only
  as a digest that the record holds or the sha256 of a file of the site, which the scan computes
  itself), and no chunk of it holds an e-mail address by the rule of ``allow.has_address``.
  The decoded text is the text nodes, comments and ``<style>`` bodies of a Page, inline text
  joined between block boundaries, every decoded attribute name and value (after
  ``html.parser`` has decoded its character references), every key and string of a JSON file,
  and the whole text of every other file. Three attribute values are exempt, each in its own
  element and attribute: the ``href`` of an ``<a>`` that is ``<Base_Url><page>`` or
  ``<Base_Url><page>#<id>`` for a Page of the site and an id that this Page holds, the ``href``
  of the exact Stylesheet link, and the ``href`` of the one README anchor of ``how.html``; and
  the ``'sha256-...'`` source of the Content-Security-Policy. (b) ``private value``: no Known_
  Private_Value of the Privacy_Record occurs in the raw text or in a decoded text of any file,
  and no atom of a Login_Name does; the values are found by one automaton pass over the folded
  text. (c) ``credit figure``: in each text node, comment, attribute value, JSON string and other
  file, no digit stands on a line that holds the letters ``credit`` in an atom, or on a line next
  to one. The scan never prints a value. There is no ``re`` here.
* A JSON file (the manifest ``rr-site.json``) is read as JSON: every key and every
  string value, after its escapes are decoded (``\\u0040`` is ``@``, ``\\/`` is
  ``/``), is checked for every private pattern, for ``http://``, ``https://``,
  ``file://``, ``javascript:`` and ``<script``; its raw text is checked for those
  URL constructs and ``<script`` as well. A JSON file that does not parse is a
  violation, and its raw text is then checked as text. The README exception does not
  apply to it.
* Colours fail closed (Requirement 14.9): a colour literal in the value of any attribute but
  ``aria-label``, ``title`` and ``alt``, or in a ``<style>`` body, is a violation.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Iterator, Mapping, Sequence

from redrabbit.report import allow
from redrabbit.report.allow import Privacy
from redrabbit.report.outdir import NAME_RE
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
_BLOCK_ELEMENTS = frozenset((
    "address", "article", "aside", "blockquote", "body", "br", "caption", "dd", "details",
    "dialog", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form",
    "h1", "h2", "h3", "h4", "h5", "h6", "head", "header", "hgroup", "hr", "html", "li",
    "main", "menu", "nav", "ol", "p", "pre", "search", "section", "summary", "table",
    "tbody", "td", "tfoot", "th", "thead", "title", "tr", "ul",
))
# A browser drops these inside a URL attribute, so ``java<TAB>script:`` is a script URL.
_URL_NOISE = frozenset("\t\n\r\x00")
_URL_CONSTRUCTS = ("http://", "https://", "file://", "javascript:")

_CSS_CONSTRUCTS = ("attr(", "@import", "@font-face", "url(")

UNLISTED = "unlisted text"
PRIVATE_VALUE = "private value"
CREDIT_FIGURE = "credit figure"
COLOUR = "colour literal"

# The attributes that hold human text: a colour-like `#106;` in them is not a colour (Requirement 14.9).
_TEXT_ATTRIBUTES = frozenset({"aria-label", "title", "alt"})
# Attributes that name a colour, where a CSS colour name (not only a literal) is a colour too.
_COLOUR_ATTRIBUTES = frozenset({
    "fill", "stroke", "color", "bgcolor", "text", "link", "alink", "vlink", "stop-color",
    "flood-color", "lighting-color", "from", "to", "by", "values",
})
_COLOUR_NAMES = frozenset("""
    aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown
    burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan
    darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid
    darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise darkviolet
    deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro
    ghostwhite gold goldenrod gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki
    lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow
    lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray
    lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine
    mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise
    mediumvioletred midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab
    orange orangered orchid palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru
    pink plum powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown
    seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen steelblue tan
    teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen
""".split())
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_AFTER_HEX = allow.ATOM_CHARS | frozenset("-")


def _has_colour(text: str) -> bool:
    """A hexadecimal colour or an ``rgb(``, ``rgba(``, ``hsl(``, ``hsla(`` form in ``text``. One pass, no ``re``."""
    size = len(text)
    index = text.find("#")
    while index >= 0:
        end = index + 1
        while end < size and text[end] in _HEX_DIGITS:
            end += 1
        if 3 <= end - index - 1 <= 8 and (end == size or text[end] not in _AFTER_HEX):
            return True
        index = text.find("#", index + 1)
    lowered = text.lower()
    for name in ("rgba", "rgb", "hsla", "hsl"):
        index = lowered.find(name)
        while index >= 0:
            end = index + len(name)
            while end < size and lowered[end].isspace():
                end += 1
            before_ok = index == 0 or lowered[index - 1] not in allow.ATOM_CHARS
            if before_ok and end < size and lowered[end] == "(":
                return True
            index = lowered.find(name, index + 1)
    return False


def _names_a_colour(value: str) -> bool:
    for part in value.replace(";", " ").replace(",", " ").split():
        if part.lower() in _COLOUR_NAMES:
            return True
    return False


def _colour_in_attribute(tag: str, attrs: Sequence[tuple[str, str | None]], key: str, value: str) -> bool:
    """Whether the attribute ``key`` holds a colour. Every attribute but the human-text ones is read."""
    lowered = key.strip().lower()
    if lowered in _TEXT_ATTRIBUTES:
        return False
    if _has_colour(value):
        return True
    if lowered in _COLOUR_ATTRIBUTES and _names_a_colour(value):
        return True
    if tag == "meta" and lowered == "content":
        names = {k.lower(): (v or "").strip().lower() for k, v in attrs}
        if names.get("name") in ("theme-color", "msapplication-tilecolor") and _names_a_colour(value):
            return True
    return False


def _without_csp_hashes(value: str) -> str:
    """``value`` without the ``'sha256-...'`` sources of a Content-Security-Policy."""
    out: list[str] = []
    position = 0
    while True:
        start = value.find("'sha256-", position)
        if start < 0:
            break
        end = value.find("'", start + 1)
        if end < 0:
            break
        out.append(value[position:start])
        position = end + 1
    out.append(value[position:])
    return "".join(out)


def _unwrapped_atoms(text: str) -> set[str]:
    """Distinct atoms outside fixed tokens. Token edges are themselves atom separators."""
    for token in allow.TOKENS:
        text = text.replace(token, " ")
    separators = {ord(ch): " " for ch in set(text) - allow.ATOM_CHARS}
    return set(text.translate(separators).split())


def _unlisted(text: str, privacy: Privacy) -> bool:
    """Assertion (a): a character or an atom of ``text`` that is not allowed."""
    extra = allow.extra_characters()
    fixed = privacy.fixed_characters
    for ch in set(text):
        if ch not in allow.TEXT_CHARS and ch not in allow.WHITESPACE and ch not in extra and ch not in fixed:
            return True
    for atom in _unwrapped_atoms(text):
        if not privacy.scan_allowed(atom):
            return True
    # The e-mail rule of the Redaction, checked again on the finished text: an address whose
    # atoms all happen to be words is still not allowed text.
    if "@" in text:
        for chunk in text.split():
            if "@" in chunk and allow.has_address(chunk):
                return True
    return False


def _private_value(text: str, privacy: Privacy) -> bool:
    """Assertion (b): a Known_Private_Value, or an atom of a Login_Name, in ``text``.

    The values are found with the automaton of the record (``Privacy.private_matcher``): one pass
    over the folded text, however many values the record holds (Requirement 15.4).
    """
    if privacy.private_values and privacy.private_matcher.any_in(allow.fold(text)):
        return True
    if privacy.logins:
        for atom in _unwrapped_atoms(text):
            if privacy.is_login(atom):
                return True
    return False


def _credit_figure(text: str) -> bool:
    """Assertion (c): a digit on a line that holds the letters ``credit`` in an atom (any letter
    case; the token ``<credits>`` does not count), or on a line next to one (Requirement 15.3)."""
    if text.isascii() and "credit" not in text.lower():
        return False
    lines = text.split("\n")
    marked = [allow.credit_word(line) for line in lines]
    last = len(lines) - 1
    for index, line in enumerate(lines):
        near = marked[index] or (index > 0 and marked[index - 1]) or (index < last and marked[index + 1])
        if near and any(digit in line for digit in allow.DIGITS):
            return True
    return any(any(digit in lines[index] for digit in allow.DIGITS) for index in allow.multiline_plan_lines(lines))


def _checked(text: str, privacy: Privacy) -> set[str]:
    """The constructs of assertions (a) and (b) that ``text`` holds."""
    found: set[str] = set()
    if _unlisted(text, privacy):
        found.add(UNLISTED)
    if _private_value(text, privacy):
        found.add(PRIVATE_VALUE)
    return found


def _node_checked(text: str, privacy: Privacy) -> set[str]:
    """``_checked`` and assertion (c), for a text that a page holds as one piece: a text node, a
    comment, an attribute name or value, a JSON key or string, or a file that is not a Page.

    Assertion (c) does not read the inline text that the scan joins between block boundaries,
    because a page puts a count or a position next to a record string in one block (a seed beside
    a reason, a line number beside a line of code), and those are not one string of a record.
    """
    found = _checked(text, privacy)
    if _credit_figure(text):
        found.add(CREDIT_FIGURE)
    return found


class _Pairs(list):
    """The (key, value) pairs of one JSON object, duplicates kept, so no string is lost."""


def _json_strings(value: object) -> Iterator[str]:
    """Every string of a decoded JSON value, keys before their values, in document order.

    The walk keeps its own stack, so the depth of the document is bounded by memory and never by
    the interpreter's recursion limit."""
    stack: list[object] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, _Pairs):
            for key, child in reversed(item):
                stack.append(child)
                stack.append(key)
        elif isinstance(item, list):
            stack.extend(reversed(item))

def _json_constructs(text: str, privacy: Privacy) -> set[str]:
    """What the decoded strings of a JSON document hold; ``invalid json`` when it does not parse."""
    try:
        document = json.loads(text, object_pairs_hook=_Pairs)
    except (ValueError, RecursionError):
        return {"invalid json"}
    found: set[str] = set()
    for string in _json_strings(document):
        found |= _node_checked(string, privacy)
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
        value = "".join(ch for ch in value if ch not in _URL_NOISE).lstrip("\x00 \t\n\r\x0c")
    lowered = value.lower()
    return {construct for construct in _URL_CONSTRUCTS if construct in lowered}


class _PageScan(HTMLParser):
    """Collects the constructs of one Page from the tokens of the HTML tokenizer."""

    def __init__(
        self, readme_href: str | None, site_links: frozenset[str], stylesheet_href: str | None, privacy: Privacy,
        repo_href: str | None = None,
    ) -> None:
        super().__init__(convert_charrefs=True)
        self.found: set[str] = set()
        self._privacy = privacy
        self.readme_anchors = 0  # README anchors accepted so far (at most one)
        self.repo_anchors = 0  # Repo anchors accepted so far (at most one; v2 sites only)
        self._readme_href = readme_href
        self._repo_href = repo_href
        self._site_links = site_links
        self._stylesheet_href = stylesheet_href
        self._in_style = False
        self._in_script = False
        self._block_text: list[str] = []

    def close(self) -> None:
        super().close()
        self._flush_text()

    # -- tokens -----------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_ELEMENTS:
            self._flush_text()
        if tag in _ELEMENTS:
            self.found.add(f"<{tag}>")
        if tag == "script":
            self.found.add("<script")
            self._in_script = True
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
        repo = (
            tag == "a"
            and self._repo_href is not None
            and self.repo_anchors == 0
            and attrs == [("href", self._repo_href)]
        )
        if repo:
            self.repo_anchors += 1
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
            if _colour_in_attribute(tag, attrs, key, text):
                self.found.add(COLOUR)
            if not ((readme or repo) and key == "href"):
                self.found |= _url_constructs(text, attribute=True)
            # The sanctioned links of the site, each in its own element and attribute only.
            exempt = key == "href" and (
                readme or repo or stylesheet or (tag == "a" and text in self._site_links)
            )
            self.found |= _node_checked(key, self._privacy)
            if not exempt:
                if tag == "meta" and key == "content":
                    text = _without_csp_hashes(text)
                self.found |= _node_checked(text, self._privacy)

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK_ELEMENTS:
            self._flush_text()
        if tag == "style":
            self._in_style = False
        if tag == "script":
            self._in_script = False

    def handle_data(self, data: str) -> None:
        if self._in_style and _has_colour(data):
            self.found.add(COLOUR)
        self._text(data)
        if not self._in_style and not self._in_script:
            self._block_text.append(data)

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

    def _flush_text(self) -> None:
        # Each node enters one chunk only, even when block elements nest deeply.
        if len(self._block_text) > 1:
            joined = "".join(self._block_text)
            self.found |= _checked(joined, self._privacy)
            self.found |= _url_constructs(joined, attribute=False)
        self._block_text.clear()

    def _text(self, text: str) -> None:
        self.found |= _node_checked(text, self._privacy)
        self.found |= _url_constructs(text, attribute=False)


def violations(
    files: Mapping[str, bytes],
    repo_url: str | None = None,
    *,
    base_url: str | None = None,
    privacy: Privacy | None = None,
    scripts: Mapping[str, str] | None = None,
    repo_anchor: bool = False,
) -> list[Violation]:
    """Every forbidden construct of ``files``, sorted by file name then construct.

    ``repo_url`` is the validated Repo_Url. It allows exactly one construct: the one
    ``<a href=...>`` to the README that ``shell.readme_url`` builds from it, on
    ``how.html``. A value that is not a valid Repo_Url allows nothing. ``base_url`` is
    the validated Base_Url of the build; without it the Base_Url is read from the
    Stylesheet links of the Pages (see the module notes). A value that is not a valid
    Base_Url allows no link. ``privacy`` is the Privacy_Record of the build (the record in force when
    it is not given; the command gives ``build.site_privacy`` of its plan); the scan adds the sha256 of
    each file of ``files`` to its digests and asserts, on its own, that all text is allowed, that no
    Known_Private_Value occurs and that no credit figure stands near the word credit (Requirement 15.8).

    ``scripts`` maps a Page name to the one inline script that the build holds for it (Requirement
    23.5): the scan removes exactly one ``<script>`` of that exact text from that Page and refuses
    every other ``<script``. ``repo_anchor`` (v2 sites) allows, on each Page, exactly one ``<a>`` whose
    only attribute is the ``href`` that equals the validated Repo_Url (Requirement 23.4).
    """
    privacy = allow.current() if privacy is None else privacy
    # The sha256 of each generated file is a digest that the site computes itself: the how Page and
    # the manifest list them (Requirement 15.11). No other hexadecimal token is allowed by its form.
    privacy = privacy.with_digests(hashlib.sha256(data).hexdigest() for data in files.values())
    readme_href: str | None = None
    if repo_url is not None:
        try:
            readme_href = readme_url(repo_url)
        except ValueError:
            readme_href = None
    spot_script = _spot_script()
    page_scripts: dict[str, str] = {}
    if spot_script is not None:
        page_scripts[SPOT_PAGE_NAME] = spot_script
    for page_name, script in (scripts or {}).items():
        if isinstance(script, str) and script:
            page_scripts[page_name] = script

    def decoded(name: str) -> str:
        text = files[name].decode("utf-8", errors="replace")
        if name in page_scripts:
            allowed = "<script>" + page_scripts[name] + "</script>"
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

        # The one inline script of a script Page, byte for byte.
        if is_page and name in page_scripts:
            allowed = "<script>" + page_scripts[name] + "</script>"
            if text.count(allowed) == 1:
                text = text.replace(allowed, "")  # the allowed script is not a violation

        if "<script" in text.lower():
            found.add("<script")  # every file, after the one allowed script is removed

        raw = text
        if is_page:
            scanner = _PageScan(readme_href if name == HOW_NAME else None, site_links, stylesheet_href, privacy,
                                repo_url if repo_anchor and repo_url is not None and readme_href is not None else None)
            scanner.feed(text)
            scanner.close()
            found |= scanner.found
            if scanner.readme_anchors == 1 and readme_href is not None:
                # The one accepted anchor holds the URL once; any other copy stays visible.
                raw = text.replace(readme_href, "", 1)
            if scanner.repo_anchors == 1 and repo_url is not None:
                raw = raw.replace(repo_url, "", 1)
        lowered = raw.lower()
        for construct in _URL_CONSTRUCTS:
            if construct in lowered:
                found.add(construct)
        if name.endswith(".json"):
            # JSON writes a backslash as two, so its raw text can look like a UNC path that the
            # value is not. Every decoded key and string is read instead, with every private
            # pattern; a file that does not parse is a violation and is read as raw text too.
            decoded = _json_constructs(text, privacy)
            found |= decoded
            if "invalid json" in decoded:
                found |= _node_checked(text, privacy)
        elif not is_page:
            # The Stylesheet and .nojekyll hold no href that looks like a path, so their whole
            # text is read as text (Requirement 14.5, 15.8).
            found |= _node_checked(text, privacy)
        # Assertion (b) also reads the raw text of every file: a Known_Private_Value is not
        # allowed to occur anywhere, in markup, in a script or in a JSON escape.
        if _private_value(raw, privacy):
            found.add(PRIVATE_VALUE)
        if name == STYLESHEET_NAME:
            lowered_css = text.lower()
            for construct in _CSS_CONSTRUCTS:
                if construct in lowered_css:
                    found.add(construct)
        result.extend(Violation(name, construct) for construct in sorted(found))
    return result

"""The Output_Scan: reads the generated files and names each forbidden construct they hold.

``violations`` takes ``name -> bytes`` and returns ``Violation`` records, one for each
(file, construct) pair. It is pure: it reads its arguments, writes nothing and never puts a
scanned value into a finding. The report command runs it before it writes and exits 1 when it
finds anything. The rules are Requirement 27 of ``.kiro/specs/report`` (they carry forward
Requirements 14.4, 14.5, 14.9, 15.8 and 23.4 to 23.5):

* Pages are read through the standard-library HTML tokenizer, so elements, attributes and text
  are what a browser reads.
* Three questions are asked of every piece of text, each on its own and none of them reads the
  output of the redaction: is every character and atom allowed (``unlisted text``), does a
  Known_Private_Value or a Login_Name atom occur (``private value``), and does a digit stand
  near the word credit (``credit figure``).
* A JSON file is read through its decoded keys and strings. Anything that cannot be parsed is a
  finding of its own and is then read as plain text.
* This module holds no regular expression.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from itertools import chain

from redrabbit.report import allow, outdir, shell

Privacy = allow.Privacy
SPOT_PAGE_NAME = shell.SPOT_NAME
_STYLESHEET = shell.STYLESHEET_NAME


@dataclass(frozen=True)
class Violation:
    """One forbidden construct in one generated file."""

    file: str
    construct: str

    def __str__(self) -> str:
        return f"{self.file}: {self.construct}"


UNLISTED = "unlisted text"
PRIVATE_VALUE = "private value"
CREDIT_FIGURE = "credit figure"
COLOUR = "colour literal"

_BANNED_ELEMENTS = frozenset({"iframe", "object", "embed", "img", "form", "base"})
_BLOCK_ELEMENTS = frozenset(
    """address article aside blockquote body br caption dd details dialog div dl dt fieldset
    figcaption figure footer form h1 h2 h3 h4 h5 h6 head header hgroup hr html li main menu nav
    ol p pre search section summary table tbody td tfoot th thead title tr ul""".split()
)
_URL_SCHEMES = ("http://", "https://", "file://", "javascript:")
_CSS_CALLS = ("attr(", "@import", "@font-face", "url(")
_URL_DROPPED = frozenset("\t\n\r\x00")
_URL_LEADING = "\x00 \t\n\r\x0c"

# Attributes whose value is prose for a person: a ``#12`` in them is not a colour.
_PROSE_ATTRIBUTES = frozenset({"aria-label", "title", "alt"})
# Attributes that carry a colour, where a plain colour name counts as well as a literal.
_PAINT_ATTRIBUTES = frozenset(
    "fill stroke color bgcolor text link alink vlink stop-color flood-color lighting-color from to by values".split()
)
_META_COLOUR_NAMES = ("theme-color", "msapplication-tilecolor")
_COLOUR_WORDS = frozenset(
    """aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet
    brown burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan
    darkblue darkcyan darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta
    darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen darkslateblue
    darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey
    dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray
    green greenyellow grey honeydew hotpink indianred indigo ivory khaki lavender lavenderblush
    lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen
    lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray lightslategrey
    lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine mediumblue
    mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise
    mediumvioletred midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive
    olivedrab orange orangered orchid palegoldenrod palegreen paleturquoise palevioletred
    papayawhip peachpuff peru pink plum powderblue purple rebeccapurple red rosybrown royalblue
    saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue slateblue slategray
    slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet wheat white
    whitesmoke yellow yellowgreen""".split()
)
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_NOT_AFTER_HEX = allow.ATOM_CHARS | frozenset("-")
_COLOUR_CALLS = ("rgba", "rgb", "hsla", "hsl")


# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------


def _hex_colour_in(text: str) -> bool:
    size = len(text)
    at = text.find("#")
    while at != -1:
        stop = at + 1
        while stop < size and text[stop] in _HEX_DIGITS:
            stop += 1
        run = stop - at - 1
        if 3 <= run <= 8 and (stop >= size or text[stop] not in _NOT_AFTER_HEX):
            return True
        at = text.find("#", at + 1)
    return False


def _colour_call_in(lowered: str, limit: int, name: str) -> bool:
    at = lowered.find(name)
    while at != -1:
        standalone = at == 0 or lowered[at - 1] not in allow.ATOM_CHARS
        cursor = at + len(name)
        while cursor < limit and lowered[cursor].isspace():
            cursor += 1
        if standalone and cursor < limit and lowered[cursor] == "(":
            return True
        at = lowered.find(name, at + 1)
    return False


def _has_colour(text: str) -> bool:
    """A ``#rgb`` style literal, or an ``rgb(``, ``rgba(``, ``hsl(`` or ``hsla(`` call, in ``text``."""
    if _hex_colour_in(text):
        return True
    lowered = text.lower()
    return any(_colour_call_in(lowered, len(text), name) for name in _COLOUR_CALLS)


def _names_a_colour(value: str) -> bool:
    words = value.replace(";", " ").replace(",", " ").split()
    return any(word.lower() in _COLOUR_WORDS for word in words)


def _colour_in_attribute(tag: str, attrs: Sequence[tuple[str, str | None]], key: str, value: str) -> bool:
    """Whether the attribute ``key`` of a ``tag`` holds a colour (prose attributes never do)."""
    name = key.strip().lower()
    if name in _PROSE_ATTRIBUTES:
        return False
    if _has_colour(value) or (name in _PAINT_ATTRIBUTES and _names_a_colour(value)):
        return True
    if tag != "meta" or name != "content":
        return False
    given = {k.lower(): (v or "").strip().lower() for k, v in attrs}
    return given.get("name") in _META_COLOUR_NAMES and _names_a_colour(value)


# ---------------------------------------------------------------------------
# The three questions asked of a piece of text
# ---------------------------------------------------------------------------


def _without_csp_hashes(value: str) -> str:
    """``value`` with each quoted ``'sha256-...'`` source of a Content-Security-Policy cut out."""
    kept: list[str] = []
    cursor = 0
    start = value.find("'sha256-")
    while start != -1:
        close = value.find("'", start + 1)
        if close == -1:
            break
        kept.append(value[cursor:start])
        cursor = close + 1
        start = value.find("'sha256-", cursor)
    return "".join(kept) + value[cursor:]


def _unwrapped_atoms(text: str) -> set[str]:
    """The distinct atoms of ``text`` once the fixed tokens are taken out (their edges separate atoms)."""
    for token in allow.TOKENS:
        text = text.replace(token, " ")
    blanks = dict.fromkeys(map(ord, set(text) - allow.ATOM_CHARS), " ")
    return set(text.translate(blanks).split())


def _unlisted(text: str, privacy: Privacy) -> bool:
    """Question (a): a character outside the allowed set, an atom that is not allowed, or an address."""
    extra = allow.extra_characters()
    fixed = privacy.fixed_characters
    for ch in set(text):
        if ch in allow.TEXT_CHARS or ch in allow.WHITESPACE or ch in extra or ch in fixed:
            continue
        return True
    if any(not privacy.scan_allowed(atom) for atom in _unwrapped_atoms(text)):
        return True
    if "@" not in text:
        return False
    return any("@" in chunk and allow.has_address(chunk) for chunk in text.split())


def _private_value(text: str, privacy: Privacy) -> bool:
    """Question (b): a Known_Private_Value of the record, or an atom that is a Login_Name."""
    if privacy.private_values and privacy.private_matcher.any_in(allow.fold(text)):
        return True
    if not privacy.logins:
        return False
    return any(privacy.is_login(atom) for atom in _unwrapped_atoms(text))


def _credit_figure(text: str) -> bool:
    """Question (c): a digit on a line with the word credit, or on a line beside one (Requirement 15.3)."""
    if text.isascii() and "credit" not in text.lower():
        return False
    rows = text.split("\n")
    def digit_in(row: str) -> bool:
        return any(d in row for d in allow.DIGITS)

    flagged = [allow.credit_word(row) for row in rows]
    for number, row in enumerate(rows):
        before = number > 0 and flagged[number - 1]
        after = number + 1 < len(rows) and flagged[number + 1]
        if (flagged[number] or before or after) and digit_in(row):
            return True
    return any(digit_in(rows[number]) for number in allow.multiline_plan_lines(rows))


def _checked(text: str, privacy: Privacy) -> set[str]:
    """The findings of questions (a) and (b) for ``text``."""
    return {
        construct
        for construct, hit in ((UNLISTED, _unlisted(text, privacy)), (PRIVATE_VALUE, _private_value(text, privacy)))
        if hit
    }


def _node_checked(text: str, privacy: Privacy) -> set[str]:
    """Questions (a), (b) and (c) for one self-contained piece of text.

    Joined inline text is not given to question (c): a page puts a count beside a record string in
    one block, and the two are not one string of a record."""
    found = _checked(text, privacy)
    if _credit_figure(text):
        found.add(CREDIT_FIGURE)
    return found


def _url_constructs(value: str, *, attribute: bool) -> set[str]:
    """The URL schemes held by ``value``; an attribute value is first cleaned the way a browser cleans it."""
    if attribute:
        value = "".join(ch for ch in value if ch not in _URL_DROPPED).lstrip(_URL_LEADING)
    return _schemes_in(value)


def _schemes_in(text: str) -> set[str]:
    lowered = text.lower()
    return {scheme for scheme in _URL_SCHEMES if scheme in lowered}


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------


class _Pairs(list):
    """The (key, value) pairs of a JSON object in file order, repeated keys included."""


def _json_strings(document: object) -> Iterator[str]:
    """Each string of a decoded document, a key before its value, in file order.

    The walk keeps a list of iterators instead of calling itself, so no nesting depth can reach the
    interpreter's recursion limit."""
    trail = [iter((document,))]
    while trail:
        for node in trail[-1]:
            if isinstance(node, str):
                yield node
            elif isinstance(node, _Pairs):
                trail.append(chain.from_iterable(node))
                break
            elif isinstance(node, list):
                trail.append(iter(node))
                break
        else:
            trail.pop()


def _json_constructs(text: str, privacy: Privacy) -> set[str]:
    """The findings in the decoded strings of a JSON text, or ``invalid json`` when it will not parse."""
    try:
        strings = list(_json_strings(json.loads(text, object_pairs_hook=_Pairs)))
    except (ValueError, RecursionError):
        return {"invalid json"}
    found = {"<script"} if any("<script" in string.lower() for string in strings) else set()
    for string in strings:
        found.update(_node_checked(string, privacy), _url_constructs(string, attribute=False))
    return found


# ---------------------------------------------------------------------------
# Scripts and links of the site
# ---------------------------------------------------------------------------


def _spot_script() -> str | None:
    """The script of the spot Page, or None when that module is missing or holds none."""
    try:
        module = importlib.import_module("redrabbit.report.spotpage")
    except ImportError:
        return None
    script = getattr(module, "SPOT_SCRIPT", None)
    if isinstance(script, str) and script:
        return script
    return None


def _without_script(text: str, script: str) -> str:
    """``text`` with the one inline ``script`` taken out, when it stands there exactly once."""
    inline = f"<script>{script}</script>"
    if text.count(inline) != 1:
        return text
    return text.replace(inline, "")


def _stylesheet_link_ok(attrs: Sequence[tuple[str, str | None]], expected_href: str | None) -> bool:
    """Whether a ``<link>`` is the one allowed link: ``rel="stylesheet"`` and the expected ``href``, nothing more."""
    if expected_href is None:
        return False
    given = dict(attrs)
    return len(attrs) == 2 and given == {"rel": "stylesheet", "href": expected_href}


def _stylesheet_prefix(attrs: Sequence[tuple[str, str | None]]) -> str | None:
    """The valid Base_Url that a link of the Stylesheet shape points under, or None for any other link."""
    given = dict(attrs)
    if len(attrs) != 2 or set(given) != {"rel", "href"} or given["rel"] != "stylesheet":
        return None
    href = given["href"] or ""
    if not href.endswith(_STYLESHEET):
        return None
    try:
        return shell.check_base_url(href[: len(href) - len(_STYLESHEET)])
    except ValueError:
        return None


class _Outline(HTMLParser):
    """The ids of a Page and the prefixes of its Stylesheet links, read before the Page is scanned."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.prefixes: set[str] = set()
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        prefix = _stylesheet_prefix(attrs) if tag == "link" else None
        if prefix is not None:
            self.prefixes.add(prefix)
        self.ids.update(value for key, value in attrs if key == "id" and value)


def _outline(text: str) -> _Outline:
    reader = _Outline()
    reader.feed(text)
    reader.close()
    return reader


def _site_prefix(outlines: Mapping[str, _Outline], given: str | None) -> str | None:
    """The Base_Url that site links must start with, or None when none is allowed.

    A given Base_Url wins (an invalid one allows nothing). Otherwise the Pages must agree on one
    prefix in their Stylesheet links; with no prefix, or several, it is the empty prefix."""
    if given is not None:
        try:
            return shell.check_base_url(given)
        except ValueError:
            return None
    seen: set[str] = set()
    for outline in outlines.values():
        seen |= outline.prefixes
    return next(iter(seen)) if len(seen) == 1 else ""


def _site_links(prefix: str | None, outlines: Mapping[str, _Outline]) -> frozenset[str]:
    """Each href the shell writes for a Page of the site, plain or with one of the Page's ids."""
    if prefix is None:
        return frozenset()
    hrefs: set[str] = set()
    for page, outline in outlines.items():
        if outdir.NAME_RE.fullmatch(page) is None:
            continue
        hrefs.add(shell.link(prefix, page))
        for anchor in outline.ids:
            try:
                hrefs.add(shell.link(prefix, page, anchor))
            except ValueError:
                pass
    return frozenset(hrefs)


# ---------------------------------------------------------------------------
# One Page
# ---------------------------------------------------------------------------


class _PageScan(HTMLParser):
    """Feeds the tokens of one Page to the rules and keeps the constructs in ``found``."""

    def __init__(
        self,
        readme_href: str | None,
        site_links: frozenset[str],
        stylesheet_href: str | None,
        privacy: Privacy,
        repo_href: str | None = None,
    ) -> None:
        super().__init__(convert_charrefs=True)
        self._privacy = privacy
        self._site_links = site_links
        self._stylesheet_href = stylesheet_href
        self._readme_href, self._repo_href = readme_href, repo_href
        self._in_script = self._in_style = False
        self._pieces: list[str] = []
        self.found: set[str] = set()
        self.readme_anchors = self.repo_anchors = 0

    def close(self) -> None:
        super().close()
        self._join_pieces()

    # tokens

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_ELEMENTS:
            self._join_pieces()
        self._note_element(tag)
        is_stylesheet = tag == "link" and _stylesheet_link_ok(attrs, self._stylesheet_href)
        if tag == "link" and not is_stylesheet:
            self.found.add("<link>")
        is_readme = self._is_anchor(tag, attrs, self._readme_href, self.readme_anchors)
        is_repo = self._is_anchor(tag, attrs, self._repo_href, self.repo_anchors)
        self.readme_anchors += is_readme
        self.repo_anchors += is_repo
        for key, value in attrs:
            self._note_attribute(tag, attrs, key, value or "", is_readme or is_repo, is_stylesheet)

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK_ELEMENTS:
            self._join_pieces()
        if tag == "style":
            self._in_style = False
        elif tag == "script":
            self._in_script = False

    def handle_data(self, data: str) -> None:
        if self._in_style and _has_colour(data):
            self.found.add(COLOUR)
        self._read(data)
        if not (self._in_style or self._in_script):
            self._pieces.append(data)

    def handle_comment(self, data: str) -> None:
        self._read(data)

    def handle_pi(self, data: str) -> None:
        self.found.add("processing instruction")

    def unknown_decl(self, data: str) -> None:
        self.found.add("declaration")

    def handle_decl(self, decl: str) -> None:
        words = decl.lower().split()
        if words and words != ["doctype", "html"]:
            self.unknown_decl(decl)

    # rules

    def _note_element(self, tag: str) -> None:
        if tag in _BANNED_ELEMENTS:
            self.found.add(f"<{tag}>")
        elif tag == "script":
            self.found.add("<script")
            self._in_script = True
        elif tag == "style":
            self._in_style = True

    @staticmethod
    def _is_anchor(tag: str, attrs: list[tuple[str, str | None]], href: str | None, taken: int) -> bool:
        """The one ``<a>`` whose only attribute is ``href``, when ``taken`` anchors of the kind are not yet used."""
        return tag == "a" and href is not None and taken == 0 and attrs == [("href", href)]

    def _note_attribute(
        self, tag: str, attrs: list[tuple[str, str | None]], key: str, text: str, own_anchor: bool, is_stylesheet: bool
    ) -> None:
        if _colour_in_attribute(tag, attrs, key, text):
            self.found.add(COLOUR)
        if key.startswith("data-"):
            self.found.add("data-* attribute")
        elif key == "style":
            self.found.add("style= attribute")
        elif len(key) > 2 and key.startswith("on"):
            self.found.add("on...= attribute")
        refresh = text.strip().lower().startswith("refresh")
        if refresh and tag == "meta" and key == "http-equiv":
            self.found.add("meta http-equiv=refresh")
        is_href = key == "href"
        if not (own_anchor and is_href):
            self.found |= _url_constructs(text, attribute=True)
        self.found |= _node_checked(key, self._privacy)
        site_link = tag == "a" and text in self._site_links
        if is_href and (own_anchor or is_stylesheet or site_link):
            return
        if tag == "meta" and key == "content":
            text = _without_csp_hashes(text)
        self.found |= _node_checked(text, self._privacy)

    def _read(self, text: str) -> None:
        self.found |= _node_checked(text, self._privacy)
        self.found |= _url_constructs(text, attribute=False)

    def _join_pieces(self) -> None:
        pieces, self._pieces = self._pieces, []
        if len(pieces) < 2:
            return
        whole = "".join(pieces)
        self.found |= _checked(whole, self._privacy)
        self.found |= _url_constructs(whole, attribute=False)


# ---------------------------------------------------------------------------
# The entry point
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Context:
    """What every file of one call is read against."""

    record: Privacy
    readme_href: str | None
    repo_href: str | None
    site_links: frozenset[str]
    stylesheet_href: str | None


def _readme_href(repo_url: str | None) -> str | None:
    if repo_url is None:
        return None
    try:
        return shell.readme_url(repo_url)
    except ValueError:
        return None


def _byte_findings(data: bytes) -> set[str]:
    """The rules that read the bytes of a file before it is decoded."""
    marks = {
        "byte order mark": data[:3] == b"\xef\xbb\xbf",
        "carriage return": b"\r" in data,
    }
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        marks["invalid utf-8"] = True
    return {mark for mark, present in marks.items() if present}


def _page_findings(name: str, text: str, context: _Context) -> tuple[set[str], str]:
    """The findings of one Page, and its text with the accepted anchor URLs taken out once."""
    readme = context.readme_href if name == shell.HOW_NAME else None
    scanner = _PageScan(readme, context.site_links, context.stylesheet_href, context.record, context.repo_href)
    scanner.feed(text)
    scanner.close()
    rest = text
    if readme is not None and scanner.readme_anchors == 1:
        rest = rest.replace(readme, "", 1)
    if context.repo_href is not None and scanner.repo_anchors == 1:
        rest = rest.replace(context.repo_href, "", 1)
    return scanner.found, rest


def _file_findings(name: str, text: str, context: _Context) -> set[str]:
    """Every rule that reads the decoded ``text`` of the file ``name``."""
    record = context.record
    found: set[str] = set()
    rest = text
    if name.endswith(".html"):
        found, rest = _page_findings(name, text, context)
    elif name.endswith(".json"):
        found = _json_constructs(text, record)
        if "invalid json" in found:
            found |= _node_checked(text, record)
    else:
        found = _node_checked(text, record)
    if "<script" in text.lower():
        found.add("<script")
    found |= _schemes_in(rest)
    if _private_value(rest, record):
        found.add(PRIVATE_VALUE)
    if name == _STYLESHEET:
        css = text.lower()
        found.update(call for call in _CSS_CALLS if call in css)
    return found


def _scripts_by_page(scripts: Mapping[str, str] | None) -> dict[str, str]:
    by_page: dict[str, str] = {}
    spot = _spot_script()
    if spot is not None:
        by_page[SPOT_PAGE_NAME] = spot
    for page, script in (scripts or {}).items():
        if isinstance(script, str) and script:
            by_page[page] = script
    return by_page


def violations(
    files: Mapping[str, bytes],
    repo_url: str | None = None,
    *,
    base_url: str | None = None,
    privacy: Privacy | None = None,
    scripts: Mapping[str, str] | None = None,
    repo_anchor: bool = False,
) -> list[Violation]:
    """Every forbidden construct of ``files``, ordered by file name and then by construct.

    ``repo_url`` is the validated Repo_Url; it allows the one README anchor of ``how.html`` and,
    with ``repo_anchor``, one anchor to the Repo_Url on each Page. ``base_url`` is the validated
    Base_Url of the build (read from the Stylesheet links when it is not given). ``privacy`` is the
    Privacy_Record of the build; the sha256 of each file is added to its digests. ``scripts`` maps a
    Page name to the one inline script that Page may hold (Requirement 23.5)."""
    record = (allow.current() if privacy is None else privacy).with_digests(
        sha256(blob).hexdigest() for blob in files.values()
    )
    readme_href = _readme_href(repo_url)
    repo_href = repo_url if repo_anchor and readme_href is not None else None
    page_scripts = _scripts_by_page(scripts)

    texts = {name: files[name].decode("utf-8", errors="replace") for name in sorted(files)}
    for page, script in page_scripts.items():
        if page in texts and page.endswith(".html"):
            texts[page] = _without_script(texts[page], script)
    outlines = {name: _outline(text) for name, text in texts.items() if name.endswith(".html")}
    prefix = _site_prefix(outlines, base_url)
    context = _Context(
        record=record,
        readme_href=readme_href,
        repo_href=repo_href,
        site_links=_site_links(prefix, outlines),
        stylesheet_href=None if prefix is None else prefix + _STYLESHEET,
    )
    return [
        Violation(name, construct)
        for name, text in texts.items()
        for construct in sorted(_byte_findings(files[name]) | _file_findings(name, text, context))
    ]
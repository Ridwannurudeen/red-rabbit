"""Output_Scan: the last check of a built site before anything is written (Requirement 27).

``violations`` is given the generated files as ``name -> bytes``. It answers with one
``Violation`` per file and forbidden construct, sorted by file and then by construct, and it
never copies a scanned value into an answer. The report command refuses to write when the
answer is not empty.

How the files are read:

* A Page goes through the standard-library HTML tokenizer, so what is checked is what a
  browser sees: elements, decoded attribute values, text nodes and comments. Markup
  declarations that the tokenizer would turn into comments, or would fail on, are findings.
* Every piece of text is asked three separate questions, and none of them looks at what the
  redaction did: are all characters and atoms allowed, does a Known_Private_Value or a
  Login_Name atom occur, and does a digit stand near the word credit.
* A JSON file is read through its decoded keys and strings; when it cannot be parsed that is
  a finding, and its raw text is read as one piece instead.
* The raw text of every file is searched once more for private values and URL schemes.

Two inputs come from outside the arguments: the Privacy_Record in force when none is given
(``allow.current``), together with the allowed characters and Generator_Atoms that ``allow``
caches from the builder's sources, and the script of ``spotpage`` when that module imports.
There is no regular expression in this module.
"""

from __future__ import annotations

import codecs
import functools
import hashlib
import importlib
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from itertools import chain
from urllib.parse import unquote

from redrabbit.report import allow, logo, outdir, shell
from redrabbit.report.allow import Privacy

# The trunk module bound these names by import; they stay importable from here.
HOW_NAME = shell.HOW_NAME
SPOT_NAME = shell.SPOT_NAME
STYLESHEET_NAME = shell.STYLESHEET_NAME
NAME_RE = outdir.NAME_RE
check_base_url = shell.check_base_url
link = shell.link
readme_url = shell.readme_url

SPOT_PAGE_NAME = SPOT_NAME

UNLISTED = "unlisted text"
PRIVATE_VALUE = "private value"
CREDIT_FIGURE = "credit figure"
COLOUR = "colour literal"
DECLARATION = "declaration"

Attrs = Sequence[tuple[str, "str | None"]]


@dataclass(frozen=True)
class Violation:
    """A forbidden construct, named by ``construct``, in the generated file ``file``."""

    file: str
    construct: str

    def __str__(self) -> str:
        return ": ".join((self.file, self.construct))


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

# Start tags that are refused outright, with the name of their finding.
_ELEMENT_FINDINGS: dict[str, tuple[str, ...]] = {
    "iframe": ("<iframe>",),
    "object": ("<object>",),
    "embed": ("<embed>",),
    "img": ("<img>",),
    "form": ("<form>",),
    "base": ("<base>",),
    "script": ("<script",),
}
# Elements whose content the tokenizer hands over raw; it never joins visible text.
_RAW_TEXT_ELEMENTS = frozenset({"script", "style"})
# Elements whose start or end closes a run of inline text.
_BLOCK_ELEMENTS = frozenset(
    "address article aside blockquote body br caption dd details dialog div dl dt fieldset "
    "figcaption figure footer form h1 h2 h3 h4 h5 h6 head header hgroup hr html li main menu "
    "nav ol p pre search section summary table tbody td tfoot th thead title tr ul".split()
)
_URL_SCHEMES = ("http://", "https://", "file://", "javascript:")
_CSS_CALLS = ("attr(", "@import", "@font-face", "url(")
# A browser deletes these from a URL attribute, then trims the leading set.
_URL_DELETED = dict.fromkeys(map(ord, "\t\n\r\x00"))
_URL_TRIMMED = "\x00 \t\n\r\x0c"
_CSP_ELEMENT = ("http-equiv", "Content-Security-Policy")
# The two ``<!`` openings that are not a markup declaration finding (``doctype`` is judged by handle_decl).
_COMMENT_OR_DOCTYPE = ("<!--", "<!doctype")

# Colours (Requirement 27.12).
_HEX_DIGITS = "0123456789abcdefABCDEF"
_AFTER_HEX = allow.ATOM_CHARS | frozenset("-")
_COLOUR_FUNCTIONS = ("rgba", "rgb", "hsla", "hsl")
_HUMAN_TEXT_ATTRIBUTES = frozenset({"aria-label", "title", "alt"})
_PAINT_ATTRIBUTES = frozenset(
    "fill stroke color bgcolor text link alink vlink stop-color flood-color lighting-color "
    "from to by values".split()
)
_COLOUR_META_NAMES = frozenset({"theme-color", "msapplication-tilecolor"})
_LIST_GAPS = str.maketrans(";,", "  ")
_COLOUR_NAMES = frozenset(
    "aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue "
    "blueviolet brown burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk "
    "crimson cyan darkblue darkcyan darkgoldenrod darkgray darkgreen darkgrey darkkhaki "
    "darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen "
    "darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue "
    "dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite "
    "gold goldenrod gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki "
    "lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan "
    "lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen "
    "lightskyblue lightslategray lightslategrey lightsteelblue lightyellow lime limegreen linen "
    "magenta maroon mediumaquamarine mediumblue mediumorchid mediumpurple mediumseagreen "
    "mediumslateblue mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream "
    "mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid "
    "palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum "
    "powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown "
    "seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen "
    "steelblue tan teal thistle tomato turquoise violet wheat white whitesmoke yellow "
    "yellowgreen".split()
)


# ---------------------------------------------------------------------------
# Colour literals
# ---------------------------------------------------------------------------


def _hex_literal_in(text: str) -> bool:
    """A ``#`` with 3 to 8 hexadecimal digits after it, and no atom character or hyphen after those."""
    pieces = text.split("#")
    last = len(pieces) - 1
    for number in range(1, len(pieces)):
        # The character after the digits is the next one of this piece, or the next '#'.
        piece = pieces[number] + ("#" if number < last else "")
        width = len(piece) - len(piece.lstrip(_HEX_DIGITS))
        if 3 <= width <= 8 and piece[width:width + 1] not in _AFTER_HEX:
            return True
    return False


def _colour_function_in(lowered: str) -> bool:
    """``rgb``, ``rgba``, ``hsl`` or ``hsla`` that starts an atom and opens a parenthesis, in lower-case text."""
    for name in _COLOUR_FUNCTIONS:
        parts = lowered.split(name)
        carried = ""
        for before, after in zip(parts, parts[1:]):
            edge = (carried + before)[-1:]
            opener = next((ch for ch in after if not ch.isspace()), "")
            if opener == "(" and (edge == "" or edge not in allow.ATOM_CHARS):
                return True
            carried = name
    return False


def _has_colour(text: str) -> bool:
    """A colour literal anywhere in ``text``; the function names are looked for in its lower-case form."""
    return _hex_literal_in(text) or _colour_function_in(text.lower())


def _colour_word_in(value: str) -> bool:
    return any(word.lower() in _COLOUR_NAMES for word in value.translate(_LIST_GAPS).split())


def _meta_names_a_colour(attrs: Attrs) -> bool:
    names = [(given or "").strip().lower() for key, given in attrs if key.lower() == "name"]
    return bool(names) and names[-1] in _COLOUR_META_NAMES


def _attribute_colour(tag: str, attrs: Attrs, key: str, value: str) -> bool:
    """Whether the value of attribute ``key`` is a colour; human-text attributes never are."""
    name = key.strip().lower()
    if name in _HUMAN_TEXT_ATTRIBUTES:
        return False
    paints = name in _PAINT_ATTRIBUTES or (tag == "meta" and name == "content" and _meta_names_a_colour(attrs))
    return _has_colour(value) or (paints and _colour_word_in(value))


# Rules on one attribute of a start tag: (finding, test of tag, attrs, name, value).
_ATTRIBUTE_RULES: tuple[tuple[str, Callable[[str, Attrs, str, str], bool]], ...] = (
    (COLOUR, _attribute_colour),
    ("data-* attribute", lambda tag, attrs, key, value: key.startswith("data-")),
    ("style= attribute", lambda tag, attrs, key, value: key == "style"),
    ("on...= attribute", lambda tag, attrs, key, value: key[:2] == "on" and len(key) > 2),
    (
        "meta http-equiv=refresh",
        lambda tag, attrs, key, value: (tag, key) == ("meta", "http-equiv")
        and value.strip().lower().startswith("refresh"),
    ),
)


# ---------------------------------------------------------------------------
# The three questions
# ---------------------------------------------------------------------------


def _unwrapped_atoms(text: str) -> set[str]:
    """The atoms of ``text`` after each fixed token is blanked; a token's edges split atoms too."""
    bare = functools.reduce(lambda rest, token: rest.replace(token, " "), allow.TOKENS, text)
    gaps = str.maketrans(dict.fromkeys(set(bare).difference(allow.ATOM_CHARS), " "))
    return set(bare.translate(gaps).split())


def _holds_address(text: str) -> bool:
    return "@" in text and any(allow.has_address(chunk) for chunk in text.split() if "@" in chunk)


# Characters that a browser deletes, or that stand for nothing visible: a drive path keeps its shape without them.
_DELETED_IN_PATHS = frozenset("\t\n\r\x00\x0b\x0c\ufffd")


def _drive_path(text: str) -> bool:
    """Whether ``text`` holds a drive letter, a colon, then a backslash or a slash, as written or percent-decoded."""
    for candidate in (text, unquote(text)):
        raw = candidate.replace("{BKSL}", chr(92))
        for colon, char in enumerate(raw):
            if char != ":":
                continue
            letter_at = colon - 1
            while letter_at >= 0 and raw[letter_at] in _DELETED_IN_PATHS:
                letter_at -= 1
            if letter_at < 0 or not (raw[letter_at].isascii() and raw[letter_at].isalpha()):
                continue
            before = raw[letter_at - 1] if letter_at >= 1 else ""
            if before.isascii() and before.isalnum():
                continue
            after = colon + 1
            while after < len(raw) and raw[after] in _DELETED_IN_PATHS:
                after += 1
            if after < len(raw) and raw[after] in chr(92) + "/":
                return True
    return False


def _unlisted(text: str, privacy: Privacy) -> bool:
    """Question (a): a stray character, an atom the record does not allow, an e-mail address or a drive path."""
    stray = set(text).difference(
        allow.TEXT_CHARS, allow.WHITESPACE, allow.extra_characters(), privacy.fixed_characters
    )
    return (
        bool(stray)
        or not all(map(privacy.scan_allowed, _unwrapped_atoms(text)))
        or _holds_address(text)
        or _drive_path(text)
    )


def _private_value(text: str, privacy: Privacy) -> bool:
    """Question (b): a Known_Private_Value (one automaton pass over the folded text) or a Login_Name atom."""
    known = bool(privacy.private_values) and privacy.private_matcher.any_in(allow.fold(text))
    return known or (bool(privacy.logins) and any(map(privacy.is_login, _unwrapped_atoms(text))))


def _credit_figure(text: str) -> bool:
    """Question (c): a digit on, or next to, a line with the word credit, or on a multi-line plan figure."""
    if text.isascii() and "credit" not in text.lower():
        return False
    rows = text.split("\n")
    near: set[int] = set()
    for index in (number for number, row in enumerate(rows) if allow.credit_word(row)):
        near.update(range(max(index - 1, 0), min(index + 2, len(rows))))
    with_digit = (lambda index: not allow.DIGITS.isdisjoint(rows[index]))
    return any(map(with_digit, sorted(near))) or any(map(with_digit, allow.multiline_plan_lines(rows)))


def _checked(text: str, privacy: Privacy) -> set[str]:
    """The answers to questions (a) and (b) for ``text``."""
    verdicts = {UNLISTED: _unlisted(text, privacy), PRIVATE_VALUE: _private_value(text, privacy)}
    return {construct for construct, hit in verdicts.items() if hit}


def _piece(text: str, privacy: Privacy) -> set[str]:
    """Questions (a), (b) and (c) for a piece that stands on its own (never for joined inline text,
    where a count beside a record string is not one string of the record)."""
    answers = _checked(text, privacy)
    return (answers | {CREDIT_FIGURE}) if _credit_figure(text) else answers


def _url_constructs(value: str, *, attribute: bool) -> set[str]:
    """The URL schemes in ``value``; an attribute value is first cleaned as a browser cleans it."""
    seen = value.translate(_URL_DELETED).lstrip(_URL_TRIMMED) if attribute else value
    return set(filter(seen.lower().__contains__, _URL_SCHEMES))


def _text_findings(text: str, privacy: Privacy, *, alone: bool) -> set[str]:
    """URL schemes and the questions for text: all three for a piece ``alone``, (a) and (b) for a joined run."""
    questions = _piece(text, privacy) if alone else _checked(text, privacy)
    return questions | _url_constructs(text, attribute=False)


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------


class _Pairs(list):
    """An object of a JSON document as its (key, value) pairs, in order and with repeated keys."""


_DONE = object()


def _json_strings(value: object) -> Iterator[str]:
    """The keys and strings of a decoded document in document order. A stack of iterators stands in
    for recursion, so a deep document cannot reach the interpreter's limit."""
    frames: list[Iterator[object]] = [iter([value])]
    while frames:
        node = next(frames[-1], _DONE)
        if node is _DONE:
            frames.pop()
        elif isinstance(node, str):
            yield node
        elif isinstance(node, _Pairs):
            frames.append(chain.from_iterable(node))
        elif isinstance(node, list):
            frames.append(iter(node))


def _json_findings(text: str, privacy: Privacy) -> set[str]:
    """A JSON file through its decoded strings; a file that will not parse is read whole instead."""
    try:
        strings = list(_json_strings(json.loads(text, object_pairs_hook=_Pairs)))
    except (ValueError, RecursionError):
        return {"invalid json"} | _piece(text, privacy)
    script = any("<script" in string.lower() for string in strings)
    readings = [_text_findings(string, privacy, alone=True) for string in strings]
    return set().union({"<script"} if script else (), *readings)


# ---------------------------------------------------------------------------
# Scripts, links and the Base_Url
# ---------------------------------------------------------------------------


def _valid(check: Callable[[str], str], value: str) -> str | None:
    """``check(value)``, or None when the check refuses the value."""
    try:
        return check(value)
    except ValueError:
        return None


def _encodable(text: str) -> bool:
    """Whether ``text`` has UTF-8 bytes; a lone surrogate has none, so no CSP source can be made of it."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _allowed_scripts(scripts: Mapping[str, str] | None) -> dict[str, str]:
    """Page name to its one allowed inline script: ``SPOT_SCRIPT`` for the spot Page, then ``scripts``."""
    try:
        spot = getattr(importlib.import_module("redrabbit.report.spotpage"), "SPOT_SCRIPT", None)
    except ImportError:
        spot = None
    merged = {SPOT_PAGE_NAME: spot}
    merged.update((page, script) for page, script in (scripts or {}).items() if isinstance(script, str) and script)
    return {page: script for page, script in merged.items() if isinstance(script, str) and script and _encodable(script)}


def _decoded(name: str, blob: bytes, script: str | None) -> str:
    """The text of a file, with the allowed inline script of a Page cut out when it stands there once.

    The logo is admitted the same way, by its exact text: `favicon.svg` that is the logo byte for byte
    reads as empty, and the Stylesheet's one logo URI (`logo.MARK_URL`) is cut out once."""
    if name == logo.FAVICON_NAME and blob == logo.LOGO_BYTES:
        return ""
    text = blob.decode("utf-8", errors="replace")
    if name == STYLESHEET_NAME:
        before, hit, after = text.partition(logo.MARK_URL)
        return before + after if hit and logo.MARK_URL not in after else text
    if script is None or not name.endswith(".html"):
        return text
    inline = "".join(("<script>", script, "</script>"))
    before, hit, after = text.partition(inline)
    return before + after if hit and inline not in after else text


def _is_stylesheet_link(attrs: Attrs, href: str | None) -> bool:
    """The one allowed ``<link>``: ``rel="stylesheet"`` and ``href``, and no other attribute."""
    return href is not None and len(attrs) == 2 and set(attrs) == {("rel", "stylesheet"), ("href", href)}


def _is_favicon_link(attrs: Attrs) -> bool:
    """The one allowed icon `<link>`: exactly the shell's `logo.FAVICON_LINK` attributes, in order."""
    return list(attrs) == [("rel", "icon"), ("type", logo.FAVICON_TYPE), ("href", logo.FAVICON_NAME)]


def _link_prefix(attrs: Attrs) -> str | None:
    """For a link of the Stylesheet shape, the valid Base_Url its ``href`` stands under; else None."""
    given = dict(attrs)
    href = given.get("href") or ""
    shaped = len(attrs) == 2 and given.get("rel") == "stylesheet" and href.endswith(STYLESHEET_NAME)
    return _valid(check_base_url, href.removesuffix(STYLESHEET_NAME)) if shaped else None


# ---------------------------------------------------------------------------
# The tokenizer
# ---------------------------------------------------------------------------


class _Tokenizer(HTMLParser):
    """``HTMLParser`` with character references decoded, and with every markup declaration that is not
    a comment or a doctype handed to ``declaration_seen`` before the base class reads it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._closing = False

    def take(self, text: str) -> _Tokenizer:
        self.feed(text)
        self.close()
        return self

    def close(self) -> None:
        self._closing = True
        super().close()

    def declaration_seen(self) -> None:
        """A declaration that is not the doctype; the outline has no use for it."""

    def parse_html_declaration(self, i: int) -> int:
        # Every ``<!`` that does not open a comment or a doctype is a bogus declaration or a marked
        # section. A buffer that stops inside ``<!--`` or ``<!doctype`` is decided when more text
        # comes, or at ``close``. Python versions differ below this point: 3.12.10 sends ``<![`` to
        # ``parse_marked_section``, which raises AssertionError on a keyword it does not know, and
        # later versions read it as a comment. A raise is read the way a browser reads it.
        opening = self.rawdata[i:i + 9].lower()
        known = opening.startswith(_COMMENT_OR_DOCTYPE)
        waiting = not self._closing and any(word.startswith(opening) for word in _COMMENT_OR_DOCTYPE)
        if not (known or waiting):
            self.declaration_seen()
        try:
            return super().parse_html_declaration(i)
        except AssertionError:
            close = self.rawdata.find(">", i + 2)
            if close >= 0:
                self.handle_comment(self.rawdata[i + 2:close])
            return close if close < 0 else close + 1


class _Outline(_Tokenizer):
    """What the other Pages need to know of a Page: its ids and the attributes of its links."""

    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[Attrs] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.ids.update(value for key, value in attrs if key == "id" and value)
        if tag == "link":
            self.links.append(attrs)


def _quoted_digest_spans(value: str) -> Iterator[tuple[int, int]]:
    """The (start, stop) of each complete quoted ``'sha256-...'`` text of ``value``, from left to right."""
    opener = "'sha256-"
    at = value.find(opener)
    while at >= 0:
        stop = value.find("'", at + len(opener)) + 1
        if not stop:
            return
        yield at, stop
        at = value.find(opener, stop)


def _without_quoted_digests(value: str) -> str:
    """``value`` with every complete quoted ``'sha256-...'`` text taken out and its two sides joined."""
    pieces: list[str] = []
    resume = 0
    for first, stop in _quoted_digest_spans(value):
        pieces.append(value[resume:first])
        resume = stop
    pieces.append(value[resume:])
    return "".join(pieces)


def _site_prefix(outlines: Mapping[str, _Outline], given: str | None) -> str | None:
    """The Base_Url of the site links: ``given`` when there is one (None when it is invalid), else the
    single valid prefix of all Stylesheet links, else the empty prefix."""
    if given is not None:
        return _valid(check_base_url, given)
    found = {_link_prefix(attrs) for outline in outlines.values() for attrs in outline.links}
    found.discard(None)
    return min(found) if len(found) == 1 else ""


def _site_links(prefix: str | None, outlines: Mapping[str, _Outline]) -> frozenset[str]:
    """The hrefs of Pages of the site under ``prefix``, bare and with each id that Page holds."""
    if prefix is None:
        return frozenset()
    pages = [name for name in outlines if NAME_RE.fullmatch(name) is not None]
    hrefs: set[str | None] = {link(prefix, page) for page in pages}
    hrefs.update(_valid(functools.partial(link, prefix, page), anchor) for page in pages for anchor in outlines[page].ids)
    hrefs.discard(None)
    return frozenset(hrefs)


class _PageScan(_Tokenizer):
    """Reads one Page token by token and gathers its findings in ``found``.

    ``accepted`` names the README and Repo anchors (``"readme"``, ``"repo"``) taken as the one
    exempt anchor of their kind. ``script_source`` is the CSP source of the Page's allowed script;
    only in the Content-Security-Policy element is it left out of the text questions."""

    def __init__(
        self,
        readme_href: str | None,
        site_links: frozenset[str],
        stylesheet_href: str | None,
        privacy: Privacy,
        repo_href: str | None = None,
        script_source: str | None = None,
    ) -> None:
        super().__init__()
        self._anchor_hrefs = (("readme", readme_href), ("repo", repo_href))
        self._links, self._sheet, self._source = site_links, stylesheet_href, script_source
        self._privacy = privacy
        self._raw: str | None = None
        self._run: list[str] = []
        self.accepted: set[str] = set()
        self.found: set[str] = set()

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._join_pieces()

    # Callbacks of the tokenizer.

    def _note(self, construct: str, *_ignored: object) -> None:
        """Record ``construct``; the arguments that the tokenizer passes along are not looked at."""
        self.found.update((construct,))

    handle_pi = functools.partialmethod(_note, "processing instruction")
    unknown_decl = functools.partialmethod(_note, DECLARATION)
    declaration_seen = functools.partialmethod(_note, DECLARATION)

    def handle_decl(self, decl: str) -> None:
        if " ".join(decl.split()).lower() not in ("", "doctype html"):
            self._note(DECLARATION)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_ELEMENTS:
            self._join_pieces()
        self.found.update(_ELEMENT_FINDINGS.get(tag, ()))
        if tag in _RAW_TEXT_ELEMENTS:
            self._raw = tag
        sheet = False
        if tag == "link" and _is_favicon_link(attrs):
            return
        if tag == "link":
            sheet = _is_stylesheet_link(attrs, self._sheet)
            if not sheet:
                self.found.add("<link>")
        own = self._own_anchor(tag, attrs)
        for key, value in attrs:
            self._attribute(tag, attrs, key, "" if value is None else value, own, sheet)

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK_ELEMENTS:
            self._join_pieces()
        if tag == self._raw:
            self._raw = None

    def handle_data(self, data: str) -> None:
        styled = self._raw == "style" and _has_colour(data)
        self.found |= _text_findings(data, self._privacy, alone=True) | ({COLOUR} if styled else set())
        if self._raw is None:
            self._run.append(data)

    def handle_comment(self, data: str) -> None:
        self.found |= _text_findings(data, self._privacy, alone=True)

    # Rules.

    def _own_anchor(self, tag: str, attrs: Attrs) -> bool:
        """Whether this start tag is the first ``<a>`` whose only attribute is the README or Repo href."""
        if tag != "a" or len(attrs) != 1 or attrs[0][0] != "href":
            return False
        for kind, href in self._anchor_hrefs:
            if href is not None and kind not in self.accepted and attrs[0][1] == href:
                self.accepted.add(kind)
                return True
        return False

    def _attribute(self, tag: str, attrs: Attrs, key: str, text: str, own: bool, sheet: bool) -> None:
        self.found.update(finding for finding, applies in _ATTRIBUTE_RULES if applies(tag, attrs, key, text))
        is_href = key == "href"
        readings = [_piece(key, self._privacy)]
        if not (own and is_href):
            readings.append(_url_constructs(text, attribute=True))
        trusted = is_href and (own or sheet or (tag == "a" and text in self._links))
        if not trusted:
            readings.append(_piece(self._without_own_digest(tag, attrs, key, text), self._privacy))
            if (tag, key) == ("meta", "content"):
                readings.append(_piece(_without_quoted_digests(text), self._privacy))
        self.found.update(*readings)

    def _without_own_digest(self, tag: str, attrs: Attrs, key: str, text: str) -> str:
        """The ``content`` of the real CSP element with the Page's own script source taken out once."""
        csp = (tag, key) == ("meta", "content") and len(attrs) == 2 and _CSP_ELEMENT in attrs
        return text.replace(self._source, "", 1) if csp and self._source else text

    def _join_pieces(self) -> None:
        if self._run[1:]:
            self.found |= _text_findings("".join(self._run), self._privacy, alone=False)
        self._run = []


# ---------------------------------------------------------------------------
# Files and the entry point
# ---------------------------------------------------------------------------


def _utf8(blob: bytes) -> bool:
    try:
        blob.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


_BYTE_RULES: tuple[tuple[str, Callable[[bytes], bool]], ...] = (
    ("byte order mark", lambda blob: blob.startswith(codecs.BOM_UTF8)),
    ("carriage return", lambda blob: b"\r" in blob),
    ("invalid utf-8", lambda blob: not _utf8(blob)),
)


def _raw_schemes(text: str) -> set[str]:
    lowered = text.lower()
    return {scheme for scheme in _URL_SCHEMES if lowered.find(scheme) >= 0}


@dataclass(frozen=True)
class _SiteReader:
    """What every file of one call is read against."""

    record: Privacy
    readme: str | None
    repo: str | None
    links: frozenset[str]
    sheet: str | None
    scripts: Mapping[str, str]

    def findings(self, name: str, blob: bytes, text: str) -> set[str]:
        read, rest = self._reading(name, text)
        marks = {"<script": "<script" in text.lower(), PRIVATE_VALUE: bool(_private_value(rest, self.record))}
        css = set(filter(text.lower().__contains__, _CSS_CALLS)) if name == STYLESHEET_NAME else set()
        bytewise = {finding for finding, applies in _BYTE_RULES if applies(blob)}
        return read | bytewise | _raw_schemes(rest) | css | {mark for mark, on in marks.items() if on}

    def _reading(self, name: str, text: str) -> tuple[set[str], str]:
        """The findings of the reading that fits the file, and the raw text left for the private pass."""
        if name.endswith(".html"):
            return self._page(name, text)
        reader = _json_findings if name.endswith(".json") else _piece
        return reader(text, self.record), text

    def _page(self, name: str, text: str) -> tuple[set[str], str]:
        readme = self.readme if name == HOW_NAME else None
        script = self.scripts.get(name)
        source = None if script is None else shell.script_source(script)
        scanner = _PageScan(readme, self.links, self.sheet, self.record, self.repo, source)
        scanner.take(text)
        rest = text
        # Each accepted anchor holds its URL once; only that copy leaves the raw text.
        for kind, href in (("readme", readme), ("repo", self.repo)):
            if kind in scanner.accepted and href is not None:
                rest = rest.replace(href, "", 1)
        return scanner.found, rest


def violations(
    files: Mapping[str, bytes],
    repo_url: str | None = None,
    *,
    base_url: str | None = None,
    privacy: Privacy | None = None,
    scripts: Mapping[str, str] | None = None,
    repo_anchor: bool = False,
) -> list[Violation]:
    """The forbidden constructs of ``files``, sorted by file name and then by construct.

    ``repo_url`` is the validated Repo_Url: it lets ``how.html`` hold its one README anchor and,
    with ``repo_anchor``, each Page one anchor to the Repo_Url itself. ``base_url`` is the Base_Url
    of the build; without it the Stylesheet links of the Pages decide (Requirement 27.7).
    ``privacy`` is the build's Privacy_Record, to which the sha256 of every file is added first.
    ``scripts`` names, per Page, the one inline script that Page may hold."""
    record = (allow.current() if privacy is None else privacy).with_digests(
        map(lambda blob: hashlib.sha256(blob).hexdigest(), files.values())
    )
    readme = None if repo_url is None else _valid(readme_url, repo_url)
    allowed = _allowed_scripts(scripts)
    names = sorted(files)
    texts = {name: _decoded(name, files[name], allowed.get(name)) for name in names}
    outlines = {name: _Outline().take(texts[name]) for name in names if name.endswith(".html")}
    prefix = _site_prefix(outlines, base_url)
    reader = _SiteReader(
        record=record,
        readme=readme,
        repo=repo_url if repo_anchor and readme is not None else None,
        links=_site_links(prefix, outlines),
        sheet=None if prefix is None else prefix + STYLESHEET_NAME,
        scripts=allowed,
    )
    return [
        Violation(name, construct)
        for name in names
        for construct in sorted(reader.findings(name, files[name], texts[name]))
    ]

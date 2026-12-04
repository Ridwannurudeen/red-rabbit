"""The Red Rabbit logo: the owner-approved artwork, the favicon file and the brand mark's CSS image.

``LOGO_SVG`` is the approved ``red-rabbit-mark.svg`` byte for byte, with LF line ends (the Site holds
no carriage return). The build writes it as ``favicon.svg``; the Stylesheet paints ``.rr-mark`` with
it as a ``data:`` URI. The Output_Scan cuts exactly these two texts out before it reads a file.
"""

from __future__ import annotations

from urllib.parse import quote

FAVICON_NAME = "favicon.svg"
FAVICON_TYPE = "image/svg+xml"

LOGO_SVG = (
    '<svg viewBox="0 0 200 200" xmlns="http://www.w3.org/2000/svg">\n'
    '  <rect x="8" y="8" width="184" height="184" rx="26" fill="none" stroke="#ff4d4f" stroke-width="12"/>\n'
    '  <g fill="#ff4d4f">\n'
    '    <rect x="62" y="30" width="26" height="74" rx="13" transform="rotate(-12 75 104)"/>\n'
    '    <rect x="112" y="30" width="26" height="74" rx="13" transform="rotate(12 125 104)"/>\n'
    '    <ellipse cx="100" cy="128" rx="48" ry="42"/>\n'
    "  </g>\n"
    '  <circle cx="82" cy="122" r="7" fill="#0a0a0b"/>\n'
    '  <circle cx="118" cy="122" r="7" fill="#0a0a0b"/>\n'
    '  <path d="M93 142 L100 149 L107 142" fill="none" stroke="#0a0a0b" stroke-width="5"'
    ' stroke-linecap="round" stroke-linejoin="round"/>\n'
    "</svg>\n"
)
LOGO_BYTES = LOGO_SVG.encode("utf-8")

# Every character outside the unreserved set is percent-encoded, so the URI holds no quote, no
# ``#`` and no raw ``http://``.
MARK_URL = 'url("data:' + FAVICON_TYPE + "," + quote(LOGO_SVG, safe="") + '")'

FAVICON_LINK = '<link rel="icon" type="' + FAVICON_TYPE + '" href="' + FAVICON_NAME + '">'

"""Design tokens of the v2 site: light only, the palette of the decided direction.

This is the only v2 module that holds a colour. ``layout2.py`` refers to every colour with
``var(--rr-...)``. Red marks ESCAPED, BLIND and LET THROUGH and the brand mark; green marks AWAKE,
CAUGHT and HELD; amber marks DID_NOT_RUN and OPEN. Only system fonts are named. Sizes are in px on
an 8 px unit.
"""

from __future__ import annotations

COLOURS: dict[str, str] = {
    "--rr-paper": "#F8F6F0",
    "--rr-surface": "#F0ECE2",
    "--rr-rule": "#D9D4C7",
    "--rr-ink": "#1A1A1A",
    "--rr-muted": "#59564E",
    "--rr-code": "#1A1A1A",
    "--rr-code-text": "#F8F6F0",
    "--rr-gutter": "#8A867C",
    "--rr-red": "#C8102E",
    "--rr-red-tint": "#FBE9EC",
    "--rr-green": "#2E7D32",
    "--rr-green-tint": "#EAF4EC",
    "--rr-amber": "#7A5600",
    "--rr-amber-tint": "#FBF3DF",
}

SHARED: dict[str, str] = {
    "--rr-u": "8px",
    "--rr-s1": "4px",
    "--rr-s2": "8px",
    "--rr-s3": "16px",
    "--rr-s4": "24px",
    "--rr-s5": "32px",
    "--rr-s6": "48px",
    "--rr-s7": "64px",
    "--rr-max": "1120px",
    "--rr-radius": "12px",
    "--rr-radius-stamp": "2px",
    "--rr-header": "56px",
    "--rr-header-small": "48px",
    "--rr-touch": "48px",
    "--rr-h1": "40px",
    "--rr-h1-small": "28px",
    "--rr-h2": "24px",
    "--rr-h3": "18px",
    "--rr-body": "16px",
    "--rr-small": "14px",
    "--rr-stamp": "12px",
    "--rr-tilt": "-1.5deg",
    "--rr-settle": "160ms",
    "--rr-hero-left": "42fr",
    "--rr-hero-right": "58fr",
    "--rr-font": 'system-ui, -apple-system, "Segoe UI", sans-serif',
    "--rr-serif": 'Georgia, "Times New Roman", serif',
    "--rr-mono": "Consolas, ui-monospace, Menlo, monospace",
}

# (text token, background token, minimum contrast ratio) for every pair the Stylesheet uses.
PAIRS: tuple[tuple[str, str, float], ...] = (
    ("--rr-ink", "--rr-paper", 4.5),
    ("--rr-ink", "--rr-surface", 4.5),
    ("--rr-muted", "--rr-paper", 4.5),
    ("--rr-muted", "--rr-surface", 4.5),
    ("--rr-code-text", "--rr-code", 4.5),
    ("--rr-gutter", "--rr-code", 4.5),
    ("--rr-red", "--rr-paper", 4.5),
    ("--rr-red", "--rr-red-tint", 4.5),
    ("--rr-green", "--rr-paper", 4.5),
    ("--rr-green", "--rr-green-tint", 4.5),
    ("--rr-amber", "--rr-paper", 4.5),
    ("--rr-amber", "--rr-amber-tint", 4.5),
    ("--rr-paper", "--rr-ink", 4.5),  # the Block button
    ("--rr-rule", "--rr-paper", 1.0),  # a rule is decoration, never the only carrier of meaning
)


def resolve(token: str) -> str:
    """The value of ``token``."""
    if token in COLOURS:
        return COLOURS[token]
    if token in SHARED:
        return SHARED[token]
    raise KeyError(f"unknown token: {token}")


def css_variables() -> str:
    """The ``:root`` block."""
    lines = [f"  {name}: {value};" for name, value in (*COLOURS.items(), *SHARED.items())]
    return ":root {\n" + "\n".join(lines) + "\n}\n"

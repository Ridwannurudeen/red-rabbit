"""Design tokens of the v4 look of the v2 page set (Requirement 25.1): dark, the calibration ledger.

This is the only module of the look that holds a colour. ``layout2.py`` refers to every colour with
``var(--rr-...)``. The names of v3 are kept: ``paper`` is the panel, ``surface`` the raised surface
and ``surface-hover`` the hover surface. State colours belong to their words only (Requirement 24.3):
red, the one accent, marks an escape, a blind rating, LET THROUGH, a false alarm and the brand mark;
green marks CAUGHT, AWAKE and HELD; amber marks DID_NOT_RUN and OPEN; blue marks a clean change that
ESCAPED and ALLOWED. Only system fonts are named. Sizes are in px.
"""

from __future__ import annotations

COLOURS: dict[str, str] = {
    # Surfaces and neutrals
    # Site v6, the security look (Requirement 28.1): near-black ground, panels one step lighter,
    # hairline rules at about 8% white and a background grid at about 3% white behind the hero.
    "--rr-canvas": "#0A0A0B",
    "--rr-paper": "#111214",
    "--rr-surface": "#17181B",
    "--rr-surface-hover": "#1D1E22",
    "--rr-rule": "#1F1F22",
    "--rr-rule-strong": "#6B727C",
    "--rr-grid": "#131314",
    "--rr-ink": "#F4F4F5",
    "--rr-ink-secondary": "#C9CDD3",
    "--rr-muted": "#9BA1AA",
    "--rr-faint": "#7C838D",
    "--rr-dim": "#8C8C8E",  # about 55% white: the second line of the hero headline
    # The dark code scope
    "--rr-code-bg": "#0E131A",
    "--rr-code-surface": "#171F2A",
    "--rr-code-rule": "#2B3646",
    "--rr-code-text": "#EDF1F5",
    "--rr-code-gutter": "#96A3B3",
    "--rr-code-add-bg": "#112C24",
    "--rr-code-add-bar": "#34D399",
    "--rr-code-del-bg": "#33161B",
    "--rr-code-del-bar": "#FB7185",
    "--rr-code-del-text": "#CBD5E1",
    # State ink
    "--rr-bad": "#FF5A5F",
    "--rr-bad-tint": "#2B1416",
    "--rr-good": "#3DD68C",
    "--rr-good-tint": "#0F2A1E",
    "--rr-wait": "#F5B544",
    "--rr-wait-tint": "#2B2210",
    "--rr-clean": "#6CB2FF",
    "--rr-clean-tint": "#101F30",
    # Focus
    "--rr-focus": "#6CB2FF",
    # Charts
    "--rr-viz-track": "#262B31",
    "--rr-viz-baseline": "#8A919B",
    "--rr-viz-caught": "#3DD68C",
    "--rr-viz-escaped": "#FF5A5F",
    "--rr-viz-escaped-hatch": "#D14349",
    "--rr-viz-notrun": "#F5B544",
    "--rr-viz-notrun-hatch": "#A87420",
    "--rr-viz-control": "#6CB2FF",
    "--rr-viz-control-hatch": "#3F7DBF",
    "--rr-viz-reviewer": "#4FB8D0",
}

SHARED: dict[str, str] = {
    "--rr-s1": "4px",
    "--rr-s2": "8px",
    "--rr-s3": "12px",
    "--rr-s4": "16px",
    "--rr-s5": "24px",
    "--rr-s6": "32px",
    "--rr-s7": "48px",
    "--rr-s8": "64px",
    "--rr-section": "128px",
    "--rr-section-small": "72px",
    "--rr-tile-w": "140px",
    "--rr-pad": "32px",
    "--rr-pad-small": "20px",
    "--rr-max": "1200px",
    "--rr-r-ctrl": "2px",
    "--rr-r-kbd": "4px",
    "--rr-r-btn": "4px",
    "--rr-r-card": "6px",
    "--rr-r-pill": "999px",
    "--rr-cell": "64px",
    "--rr-tight": "-0.03em",
    "--rr-header": "56px",
    "--rr-header-small": "48px",
    "--rr-touch": "48px",
    "--rr-t-hero": "72px",
    "--rr-t-hero-small": "40px",
    "--rr-t-h1": "56px",
    "--rr-t-h1-small": "36px",
    "--rr-t-h2": "44px",
    "--rr-t-h2-small": "30px",
    "--rr-t-h3": "22px",
    "--rr-t-lead": "20px",
    "--rr-t-promise": "18px",
    "--rr-t-body": "16px",
    "--rr-t-ui": "14px",
    "--rr-t-code": "13.5px",
    "--rr-t-code-small": "12.5px",
    "--rr-t-figure": "32px",
    "--rr-t-figure-small": "26px",
    "--rr-t-big": "96px",
    "--rr-t-big-small": "56px",
    "--rr-t-final": "88px",
    "--rr-t-final-small": "40px",
    "--rr-t-micro": "11px",
    "--rr-t-stamp": "11.5px",
    "--rr-tilt": "-1.5deg",
    "--rr-settle": "160ms",
    "--rr-fast": "120ms",
    "--rr-fade": "600ms",
    "--rr-hero-left": "42fr",
    "--rr-hero-right": "58fr",
    "--rr-font": '-apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif',
    "--rr-mono": '"SFMono-Regular", ui-monospace, Consolas, "Liberation Mono", Menlo, monospace',
}

TEXT = 4.5  # WCAG AA for text
UI = 3.0  # WCAG AA for large text, a control border, a focus ring and a chart fill against its track
DECORATION = 1.0  # a hairline rule never carries meaning alone

SURFACES = ("--rr-canvas", "--rr-paper", "--rr-surface", "--rr-surface-hover")
STATES = (
    ("--rr-bad", "--rr-bad-tint"),
    ("--rr-good", "--rr-good-tint"),
    ("--rr-wait", "--rr-wait-tint"),
    ("--rr-clean", "--rr-clean-tint"),
)

# (foreground token, background token, minimum contrast ratio) for every pair the Stylesheet uses.
PAIRS: tuple[tuple[str, str, float], ...] = (
    *((fg, bg, TEXT) for fg in ("--rr-ink", "--rr-ink-secondary", "--rr-muted") for bg in SURFACES),
    # faint is for canvas, panel and raised only: it fails on hover (Requirement 25.2)
    *(("--rr-faint", bg, TEXT) for bg in SURFACES[:3]),
    # text on a solid fill: the canvas colour on ink and on each state colour
    *(("--rr-canvas", bg, TEXT) for bg in ("--rr-ink", "--rr-bad", "--rr-good", "--rr-wait", "--rr-clean")),
    ("--rr-paper", "--rr-ink", TEXT),
    ("--rr-code-text", "--rr-code-bg", TEXT),
    ("--rr-code-text", "--rr-code-surface", TEXT),
    ("--rr-code-text", "--rr-code-add-bg", TEXT),
    ("--rr-code-del-text", "--rr-code-del-bg", TEXT),
    ("--rr-code-gutter", "--rr-code-bg", TEXT),
    ("--rr-code-gutter", "--rr-code-surface", TEXT),
    ("--rr-code-gutter", "--rr-code-add-bg", TEXT),
    ("--rr-code-gutter", "--rr-code-del-bg", TEXT),
    ("--rr-code-add-bar", "--rr-code-add-bg", TEXT),
    ("--rr-code-del-bar", "--rr-code-del-bg", TEXT),
    *((ink, bg, TEXT) for ink, tint in STATES for bg in (*SURFACES, tint)),
    *(("--rr-rule-strong", bg, UI) for bg in SURFACES),
    *(("--rr-rule-strong", tint, UI) for _, tint in STATES),
    *(("--rr-focus", bg, UI) for bg in (*SURFACES, "--rr-code-bg", "--rr-bad-tint", "--rr-wait-tint")),
    *((fill, "--rr-viz-track", UI) for fill in (
        "--rr-viz-baseline", "--rr-viz-caught", "--rr-viz-escaped", "--rr-viz-escaped-hatch", "--rr-viz-notrun",
        "--rr-viz-notrun-hatch", "--rr-viz-control", "--rr-viz-control-hatch", "--rr-viz-reviewer")),
    ("--rr-rule", "--rr-paper", DECORATION),
    # Site v6: the muted second line of the hero headline, on the canvas and on the hero grid line
    ("--rr-dim", "--rr-canvas", TEXT),
    ("--rr-dim", "--rr-grid", TEXT),
    ("--rr-grid", "--rr-canvas", DECORATION),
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

"""Design tokens of the v3 look of the v2 page set (Requirement 24.2): light only, the calibration ledger.

This is the only module of the look that holds a colour. ``layout2.py`` refers to every colour with
``var(--rr-...)``. State colours belong to their words only (Requirement 24.3): red marks an escape,
a blind rating, LET THROUGH, a false alarm and the brand mark; green marks CAUGHT, AWAKE and HELD;
amber marks DID_NOT_RUN and OPEN; blue marks a clean change that ESCAPED and ALLOWED. Only system
fonts are named. Sizes are in px on a 4 px half step.
"""

from __future__ import annotations

COLOURS: dict[str, str] = {
    # Surfaces and neutrals
    "--rr-canvas": "#F5F6F8",
    "--rr-paper": "#FFFFFF",
    "--rr-surface": "#ECEFF3",
    "--rr-surface-hover": "#E2E6ED",
    "--rr-rule": "#CFD6DF",
    "--rr-rule-strong": "#737E8E",
    "--rr-ink": "#101419",
    "--rr-ink-secondary": "#333D4B",
    "--rr-muted": "#525D6B",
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
    "--rr-code-placeholder": "#FBBF24",
    # State ink
    "--rr-bad": "#B81424",
    "--rr-bad-tint": "#FDF0F1",
    "--rr-good": "#0B6648",
    "--rr-good-tint": "#EBF7F2",
    "--rr-wait": "#854D00",
    "--rr-wait-tint": "#FEF6E7",
    "--rr-clean": "#1D4B7A",
    "--rr-clean-tint": "#EEF4FA",
    # Focus
    "--rr-focus": "#0055CC",
    "--rr-focus-dark": "#60A5FA",
    # Charts
    "--rr-viz-track": "#DCE1E8",
    "--rr-viz-baseline": "#3D4856",
    "--rr-viz-caught": "#0B6648",
    "--rr-viz-escaped": "#B81424",
    "--rr-viz-escaped-hatch": "#7F0D18",
    "--rr-viz-notrun": "#A15C00",
    "--rr-viz-notrun-hatch": "#6B3B00",
    "--rr-viz-control": "#1D4B7A",
    "--rr-viz-control-hatch": "#113050",
    "--rr-viz-reviewer": "#155E75",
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
    "--rr-max": "1120px",
    "--rr-r-none": "0px",
    "--rr-r-ctrl": "2px",
    "--rr-r-kbd": "4px",
    "--rr-header": "56px",
    "--rr-header-small": "48px",
    "--rr-touch": "48px",
    "--rr-t-hero": "42px",
    "--rr-t-hero-small": "30px",
    "--rr-t-h1": "36px",
    "--rr-t-h1-small": "26px",
    "--rr-t-h2": "24px",
    "--rr-t-h2-small": "20px",
    "--rr-t-h3": "17px",
    "--rr-t-lead": "18px",
    "--rr-t-promise": "18px",
    "--rr-t-body": "16px",
    "--rr-t-ui": "14px",
    "--rr-t-code": "13.5px",
    "--rr-t-code-small": "12.5px",
    "--rr-t-figure": "32px",
    "--rr-t-figure-small": "26px",
    "--rr-t-micro": "11px",
    "--rr-t-stamp": "11.5px",
    "--rr-tilt": "-1.5deg",
    "--rr-settle": "160ms",
    "--rr-fast": "120ms",
    "--rr-hero-left": "42fr",
    "--rr-hero-right": "58fr",
    "--rr-font": '-apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif',
    "--rr-mono": '"SFMono-Regular", ui-monospace, Consolas, "Liberation Mono", Menlo, monospace',
}

TEXT = 4.5  # WCAG AA for text
UI = 3.0  # WCAG AA for a control border, a focus ring and a chart fill against its track
DECORATION = 1.0  # a hairline rule never carries meaning alone

# (foreground token, background token, minimum contrast ratio) for every pair the Stylesheet uses.
PAIRS: tuple[tuple[str, str, float], ...] = (
    *((fg, bg, TEXT) for fg in ("--rr-ink", "--rr-ink-secondary", "--rr-muted")
      for bg in ("--rr-canvas", "--rr-paper", "--rr-surface", "--rr-surface-hover")),
    *(("--rr-paper", bg, TEXT) for bg in ("--rr-ink", "--rr-bad", "--rr-good", "--rr-wait", "--rr-clean")),
    ("--rr-code-gutter", "--rr-ink", TEXT),  # the label of a picked probe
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
    ("--rr-code-placeholder", "--rr-code-bg", TEXT),
    *((ink, bg, TEXT) for ink, tint in (("--rr-bad", "--rr-bad-tint"), ("--rr-good", "--rr-good-tint"),
                                         ("--rr-wait", "--rr-wait-tint"), ("--rr-clean", "--rr-clean-tint"))
      for bg in ("--rr-canvas", "--rr-paper", "--rr-surface", tint)),
    *(("--rr-rule-strong", bg, UI) for bg in ("--rr-paper", "--rr-canvas", "--rr-surface")),
    *(("--rr-focus", bg, UI) for bg in ("--rr-paper", "--rr-canvas", "--rr-surface", "--rr-bad-tint", "--rr-wait-tint")),
    ("--rr-focus-dark", "--rr-code-bg", UI),
    ("--rr-focus-dark", "--rr-ink", UI),
    *((fill, "--rr-viz-track", UI) for fill in (
        "--rr-viz-baseline", "--rr-viz-caught", "--rr-viz-escaped", "--rr-viz-escaped-hatch", "--rr-viz-notrun",
        "--rr-viz-notrun-hatch", "--rr-viz-control", "--rr-viz-control-hatch", "--rr-viz-reviewer")),
    ("--rr-rule", "--rr-paper", DECORATION),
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

"""Design tokens of the report: the only module that holds a colour.

Every colour, spacing step and type size of the Stylesheet is defined here as a
CSS custom property. ``layout.py`` refers to them with ``var(--rr-...)`` only.
Only system fonts are named. No font file, import or URL is involved.
"""

from __future__ import annotations

CODE_LINES = 10

# Colours differ per scheme. Name -> (light, dark).
COLOURS: dict[str, tuple[str, str]] = {
    "--rr-bg": ("#f8f6f0", "#191918"),
    "--rr-fg": ("#242421", "#f2efe7"),
    "--rr-muted": ("#55554f", "#bcb9b0"),
    "--rr-surface": ("#eeece4", "#252522"),
    "--rr-border": ("#797970", "#8c8c81"),
    "--rr-accent": ("#b42318", "#ff8a7a"),
    "--rr-accent-bg": ("#fde8e4", "#3d1814"),
    "--rr-accent-fg": ("#6b0f08", "#ffd9d3"),
    "--rr-link": ("#242421", "#f2efe7"),
}

# Scheme independent values: spacing, type scale, measure and font stacks.
SHARED: dict[str, str] = {
    "--rr-space-1": "0.25rem",
    "--rr-space-2": "0.5rem",
    "--rr-space-3": "1rem",
    "--rr-space-4": "1.5rem",
    "--rr-space-5": "2.5rem",
    "--rr-space-6": "4rem",
    "--rr-space-7": "6rem",
    "--rr-text-0": "0.875rem",
    "--rr-text-1": "1rem",
    "--rr-text-2": "1.25rem",
    "--rr-text-3": "1.625rem",
    "--rr-text-4": "2.125rem",
    "--rr-display": "clamp(2.5rem, 5vw, 4.5rem)",
    "--rr-display-leading": "1.04",
    "--rr-display-measure": "16ch",
    "--rr-coverage": "99.29%",
    "--rr-guarded": "33.333%",
    "--rr-touch": "2.75rem",
    "--rr-measure": "46rem",
    "--rr-wide": "80rem",  # the one column that header, main and footer share
    "--rr-col-id": "5.5rem",  # the id column of a map
    "--rr-col-text": "30%",  # the criterion column of a map
    "--rr-gate-min": "18rem",  # the narrowest gate in the verdict summary
    "--rr-radius-1": "0.375rem",
    "--rr-radius-2": "0.75rem",
    "--rr-radius-pill": "62.5rem",
    "--rr-mark": "0.625rem",  # the side of the square mark of the brand
    "--rr-track": "0.08em",  # the letter spacing of small capitals
    "--rr-tight": "-0.02em",  # the letter spacing of large headings
    "--rr-underline": "0.15em",  # the offset and weight of an underline
    "--rr-code": "0.92em",  # inline code, relative to the text around it
    "--rr-code-lines": str(CODE_LINES),
    "--rr-code-leading": "1.45",
    "--rr-code-gutter": "2ch",
    "--rr-code-height": "calc(var(--rr-code-lines) * var(--rr-code-leading) * var(--rr-text-0) + var(--rr-space-3))",
    "--rr-font": 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
    "--rr-mono": 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace',
    "--rr-display-font": 'Georgia, "Times New Roman", serif',
}

SCHEMES: tuple[str, ...] = ("light", "dark")

# (text token, background token, minimum contrast ratio)
PAIRS: tuple[tuple[str, str, float], ...] = (
    ("--rr-fg", "--rr-bg", 4.5),
    ("--rr-muted", "--rr-bg", 4.5),
    ("--rr-fg", "--rr-surface", 4.5),
    ("--rr-fg", "--rr-accent-bg", 4.5),  # .rr-evidence inside .rr-cell--escaped
    ("--rr-muted", "--rr-surface", 4.5),
    ("--rr-accent", "--rr-bg", 4.5),
    ("--rr-accent", "--rr-surface", 4.5),
    ("--rr-accent-fg", "--rr-accent-bg", 4.5),
    ("--rr-accent-fg", "--rr-bg", 4.5),  # the verdict of an escaped cell
    ("--rr-link", "--rr-bg", 4.5),
    ("--rr-link", "--rr-surface", 4.5),
    ("--rr-border", "--rr-bg", 3.0),
)


def resolve(scheme: str, token: str) -> str:
    """Return the value of ``token`` in ``scheme`` (``light`` or ``dark``)."""
    if scheme not in SCHEMES:
        raise KeyError(f"unknown scheme: {scheme}")
    if token in COLOURS:
        return COLOURS[token][SCHEMES.index(scheme)]
    if token in SHARED:
        return SHARED[token]
    raise KeyError(f"unknown token: {token}")


def _declarations(scheme: str, include_shared: bool, indent: str) -> str:
    lines = [f"{indent}{name}: {resolve(scheme, name)};" for name in COLOURS]
    if include_shared:
        lines += [f"{indent}{name}: {value};" for name, value in SHARED.items()]
    return "\n".join(lines)


def css_variables() -> str:
    """The ``:root`` block (light) and the dark override inside a media query."""
    light = ":root {\n" + _declarations("light", True, "  ") + "\n}\n"
    dark = (
        "@media (prefers-color-scheme: dark) {\n"
        "  :root {\n" + _declarations("dark", False, "    ") + "\n  }\n"
        "}\n"
    )
    return light + dark

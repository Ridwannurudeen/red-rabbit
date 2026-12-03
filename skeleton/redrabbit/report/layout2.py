"""The Stylesheet rules of the v2 site (Requirement 23.6).

Every colour, size and space is a ``var(--rr-...)`` of ``tokens2.py``. Light only. No font file,
import, URL or ``attr()`` is used, and no rule needs a slash or a backslash, because the scan reads
the Stylesheet as text. The widths of the bars are classes written from numbers by ``stylesheet``,
because a page may hold no ``style=`` attribute.
"""

from __future__ import annotations

from typing import Sequence

from redrabbit.report.tokens2 import css_variables

_RULES = """\
*, *::before, *::after {
  box-sizing: border-box;
}

html {
  color-scheme: light;
  -webkit-text-size-adjust: 100%;
  text-size-adjust: 100%;
}

body {
  margin: 0;
  color: var(--rr-ink);
  background: var(--rr-paper);
  font-family: var(--rr-font);
  font-size: var(--rr-body);
  line-height: 1.55;
  font-variant-numeric: tabular-nums;
}

header, main, footer {
  width: min(100% - 32px, var(--rr-max));
  margin: 0 auto;
}

header {
  box-sizing: border-box;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--rr-s4);
  min-height: var(--rr-header);
  border-bottom: 1px solid var(--rr-rule);
}

.rr-brand {
  display: inline-flex;
  align-items: center;
  gap: var(--rr-s2);
  flex: none;
  min-height: var(--rr-touch);
  color: var(--rr-ink);
  font-family: var(--rr-serif);
  font-size: var(--rr-h3);
  font-weight: 700;
  text-decoration: none;
}

.rr-mark {
  display: inline-block;
  width: 12px;
  height: 12px;
  background: var(--rr-red);
  border-radius: 2px;
}

.rr-nav {
  display: flex;
  align-items: center;
  gap: var(--rr-s4);
  overflow-x: auto;
  scrollbar-width: none;
  font-size: var(--rr-small);
}

.rr-nav::-webkit-scrollbar {
  display: none;
}

.rr-nav a {
  display: inline-flex;
  align-items: center;
  flex: none;
  min-height: var(--rr-touch);
  color: var(--rr-muted);
  text-decoration: none;
  white-space: nowrap;
  border-bottom: 2px solid transparent;
  border-top: 2px solid transparent;
}

.rr-nav a:hover {
  color: var(--rr-ink);
}

.rr-nav a[aria-current="page"] {
  color: var(--rr-ink);
  font-weight: 700;
  border-bottom-color: var(--rr-ink);
}

.rr-ext {
  display: inline-block;
  margin-left: var(--rr-s1);
  transform: rotate(-45deg);
}

main {
  padding-bottom: var(--rr-s7);
}

main > h1:first-child {
  margin-top: var(--rr-s6);
}

main > h1:first-child + .rr-sub {
  max-width: 64ch;
}

.rr-val {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s2);
  font-family: var(--rr-mono);
  font-size: var(--rr-small);
}

.rr-yours {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s3);
  font-weight: 700;
}

.rr-yours [hidden] {
  display: none;
}

footer {
  padding: var(--rr-s4) 0 var(--rr-s6);
  border-top: 1px solid var(--rr-rule);
  color: var(--rr-muted);
  font-size: var(--rr-small);
}

h1, h2, h3 {
  font-family: var(--rr-serif);
  font-weight: 700;
  color: var(--rr-ink);
  text-wrap: balance;
}

h1 {
  margin: 0 0 var(--rr-s3);
  font-size: var(--rr-h1);
  line-height: 1.08;
}

h2 {
  margin: var(--rr-s6) 0 var(--rr-s3);
  font-size: var(--rr-h2);
  line-height: 1.2;
}

h3 {
  margin: var(--rr-s4) 0 var(--rr-s2);
  font-size: var(--rr-h3);
  line-height: 1.25;
}

p, ul, ol, dl {
  margin: 0 0 var(--rr-s3);
}

p, li, dd {
  max-width: 72ch;
}

a {
  color: var(--rr-ink);
  text-underline-offset: 3px;
}

a:focus-visible, button:focus-visible, summary:focus-visible, .rr-scroll:focus-visible {
  outline: 3px solid var(--rr-ink);
  outline-offset: 2px;
}

code {
  font-family: var(--rr-mono);
  font-size: var(--rr-small);
  padding: 0 var(--rr-s1);
  border-radius: 4px;
  background: var(--rr-surface);
}

kbd {
  font-family: var(--rr-mono);
  font-size: var(--rr-stamp);
  padding: 0 6px;
  border: 1px solid currentColor;
  border-radius: 4px;
}

.rr-muted {
  color: var(--rr-muted);
}

.rr-sub {
  max-width: 44ch;
  margin: 0 0 var(--rr-s4);
  color: var(--rr-muted);
  font-size: 18px;
}

.rr-eyebrow {
  margin: 0 0 var(--rr-s2);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-stamp);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-hero {
  display: grid;
  grid-template-columns: var(--rr-hero-left) var(--rr-hero-right);
  grid-template-areas: "head game" "bars game";
  grid-template-rows: auto 1fr;
  column-gap: var(--rr-s6);
  row-gap: var(--rr-s4);
  align-items: start;
  padding: var(--rr-s6) 0 var(--rr-s7);
}

.rr-head {
  grid-area: head;
}

.rr-bars {
  grid-area: bars;
}

.rr-game {
  grid-area: game;
  min-width: 0;
}

.rr-bar {
  margin: 0 0 var(--rr-s4);
}

.rr-bar h2 {
  margin: 0 0 var(--rr-s2);
  font-family: var(--rr-font);
  font-size: var(--rr-small);
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--rr-muted);
}

.rr-bar-row {
  display: grid;
  grid-template-columns: 56px minmax(0, 1fr) 6ch 168px;
  align-items: center;
  gap: var(--rr-s2);
  margin: 0 0 var(--rr-s2);
  font-size: var(--rr-small);
}

.rr-bar-row b {
  font-family: var(--rr-mono);
  font-weight: 700;
}

.rr-track {
  display: block;
  height: 12px;
  border-radius: 6px;
  background: var(--rr-rule);
  overflow: hidden;
}

.rr-fill {
  display: block;
  height: 100%;
  background: var(--rr-ink);
}

.rr-card {
  padding: var(--rr-s4);
  border: 1px solid var(--rr-rule);
  border-radius: var(--rr-radius);
  background: var(--rr-surface);
}

.rr-card h2, .rr-card h3 {
  margin-top: 0;
}

.rr-cards {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: var(--rr-s4);
  margin: 0 0 var(--rr-s6);
}

.rr-cards .rr-card {
  display: flex;
  flex-direction: column;
  gap: var(--rr-s2);
}

.rr-facts {
  margin: 0;
  padding: 0;
  list-style: none;
}

.rr-facts li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--rr-s2);
  padding: var(--rr-s2) 0;
  border-top: 1px solid var(--rr-rule);
}

.rr-cols {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  column-gap: var(--rr-s4);
}

.rr-go {
  margin: auto 0 0;
  padding-top: var(--rr-s2);
  font-weight: 700;
}

.rr-play {
  padding: var(--rr-s4);
  border: 1px solid var(--rr-ink);
  border-radius: var(--rr-radius);
  background: var(--rr-paper);
}

.rr-play-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--rr-s3);
  margin: 0 0 var(--rr-s3);
}

.rr-play-head h2 {
  margin: 0;
  font-size: var(--rr-h3);
}

.rr-count {
  font-family: var(--rr-mono);
  font-size: var(--rr-small);
  color: var(--rr-muted);
}

.rr-timer {
  display: inline-flex;
  align-items: center;
  gap: var(--rr-s2);
  font-family: var(--rr-mono);
  font-size: var(--rr-small);
}

.rr-unit::after {
  content: "s";
}

.rr-timer output {
  min-width: 2ch;
  text-align: right;
  font-weight: 700;
}

.rr-round {
  margin: 0 0 var(--rr-s4);
  padding: 0 0 var(--rr-s4);
  border-bottom: 1px solid var(--rr-rule);
}

.rr-js .rr-round {
  margin: 0;
  padding: 0;
  border: 0;
}

.rr-js .rr-off {
  display: none;
}

.rr-title {
  margin: 0 0 var(--rr-s1);
  font-family: var(--rr-mono);
  font-size: var(--rr-stamp);
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--rr-muted);
}

.rr-promise {
  max-width: none;
  margin: 0 0 var(--rr-s3);
  font-family: var(--rr-serif);
  font-size: 20px;
  line-height: 1.35;
}

.rr-code, .rr-pre {
  margin: 0 0 var(--rr-s3);
  padding: var(--rr-s3) 0;
  border-radius: var(--rr-radius);
  background: var(--rr-code);
  color: var(--rr-code-text);
  font-family: var(--rr-mono);
  font-size: var(--rr-small);
  line-height: 1.5;
  overflow-x: auto;
}

.rr-pre {
  padding: var(--rr-s3);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.rr-code code {
  display: block;
  padding: 0;
  background: none;
  font-size: inherit;
}

.rr-cl {
  display: grid;
  grid-template-columns: 4ch 2ch 1fr;
  gap: 0 var(--rr-s2);
  padding: 0 var(--rr-s3);
  white-space: pre;
}

.rr-ln {
  color: var(--rr-gutter);
  text-align: right;
}

.rr-tag {
  color: var(--rr-gutter);
}

.rr-cl-add {
  background: color-mix(in srgb, var(--rr-code-text) 14%, var(--rr-code));
  font-weight: 700;
}

.rr-cl-add .rr-tag {
  color: var(--rr-code-text);
}

.rr-cl-del .rr-tx {
  color: var(--rr-gutter);
  text-decoration: line-through;
}

.rr-path {
  margin: 0 0 var(--rr-s2);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-stamp);
}

.rr-actions {
  display: flex;
  gap: var(--rr-s3);
  margin: 0 0 var(--rr-s3);
}

.rr-btn {
  flex: 1;
  min-height: var(--rr-touch);
  padding: 0 var(--rr-s4);
  border: 2px solid var(--rr-ink);
  border-radius: var(--rr-radius);
  font: inherit;
  font-weight: 700;
  cursor: pointer;
}

.rr-btn kbd {
  margin-left: var(--rr-s2);
}

.rr-btn-ship {
  background: var(--rr-paper);
  color: var(--rr-ink);
}

.rr-btn-block {
  background: var(--rr-ink);
  color: var(--rr-paper);
}

.rr-btn-ghost {
  flex: none;
  background: transparent;
  color: var(--rr-ink);
}

.rr-btn:disabled {
  opacity: 0.45;
  cursor: default;
}

.rr-start {
  min-height: var(--rr-touch);
  padding: 0 var(--rr-s3);
  border: 2px solid var(--rr-ink);
  border-radius: var(--rr-radius);
  background: transparent;
  color: var(--rr-ink);
  font: inherit;
  font-size: var(--rr-small);
  font-weight: 700;
  cursor: pointer;
}

.rr-feedback {
  margin: 0 0 var(--rr-s3);
  padding: var(--rr-s3);
  border: 1px solid var(--rr-rule);
  border-radius: var(--rr-radius);
  background: var(--rr-surface);
}

.rr-feedback p {
  margin: 0 0 var(--rr-s2);
}

.rr-js .rr-feedback {
  display: none;
}

.rr-js .rr-done .rr-feedback {
  display: block;
}

.rr-js .rr-nojs {
  display: none;
}

.rr-reveal {
  margin: 0 0 var(--rr-s3);
  border: 1px solid var(--rr-rule);
  border-radius: var(--rr-radius);
  background: var(--rr-surface);
}

.rr-reveal summary, .rr-drawer summary {
  min-height: var(--rr-touch);
  padding: var(--rr-s2) var(--rr-s3);
  font-weight: 700;
  cursor: pointer;
}

.rr-reveal > div, .rr-drawer > div {
  padding: 0 var(--rr-s3) var(--rr-s3);
}

.rr-drawer {
  margin: 0 0 var(--rr-s2);
  border: 1px solid var(--rr-rule);
  border-radius: var(--rr-radius);
  background: var(--rr-paper);
}

.rr-result {
  margin: var(--rr-s3) 0 0;
  padding: var(--rr-s4);
  border: 2px solid var(--rr-ink);
  border-radius: var(--rr-radius);
  background: var(--rr-paper);
}

.rr-result[hidden] {
  display: none;
}

.rr-result h3 {
  margin-top: 0;
}

.rr-lines {
  margin: 0 0 var(--rr-s3);
  padding: 0;
  list-style: none;
}

.rr-lines li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s2);
  padding: var(--rr-s2) 0;
  border-top: 1px solid var(--rr-rule);
}

.rr-lines li:first-child {
  border-top: 0;
}

.rr-stamp {
  display: inline-block;
  padding: 3px 8px;
  border: 2px solid currentColor;
  border-radius: var(--rr-radius-stamp);
  font-family: var(--rr-mono);
  font-size: var(--rr-stamp);
  font-weight: 700;
  letter-spacing: 0.08em;
  line-height: 1.3;
  text-transform: uppercase;
  white-space: nowrap;
  color: var(--rr-ink);
  background: var(--rr-paper);
}

.rr-stamp-bad {
  color: var(--rr-red);
  background: var(--rr-red-tint);
}

.rr-stamp-good {
  color: var(--rr-green);
  background: var(--rr-green-tint);
}

.rr-stamp-wait {
  color: var(--rr-amber);
  background: var(--rr-amber-tint);
}

.rr-tilt {
  margin-inline: 2px var(--rr-s1);
  transform: rotate(var(--rr-tilt));
  animation: rr-settle var(--rr-settle) ease-out;
}

@keyframes rr-settle {
  from {
    transform: rotate(-4deg) scale(1.08);
  }
  to {
    transform: rotate(var(--rr-tilt)) scale(1);
  }
}

.rr-table {
  width: 100%;
  margin: 0 0 var(--rr-s4);
  border-collapse: collapse;
  font-size: var(--rr-small);
}

.rr-table th, .rr-table td {
  padding: var(--rr-s2) var(--rr-s3);
  border-bottom: 1px solid var(--rr-rule);
  text-align: left;
  vertical-align: top;
}

.rr-table thead th {
  background: var(--rr-surface);
  color: var(--rr-muted);
  font-size: var(--rr-stamp);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-table tbody th {
  font-weight: 400;
}

.rr-dl dt {
  margin: var(--rr-s3) 0 var(--rr-s1);
  color: var(--rr-muted);
  font-size: var(--rr-small);
}

.rr-dl dd {
  margin: 0;
}

.rr-quote {
  padding: var(--rr-s3);
  border-left: 4px solid var(--rr-rule);
  background: var(--rr-paper);
  font-family: var(--rr-mono);
  font-size: var(--rr-small);
  max-width: 88ch;
}

.rr-table .rr-stamp {
  transform: none;
  animation: none;
}

.rr-label {
  display: none;
}

.rr-scroll {
  overflow-x: auto;
  margin: 0 0 var(--rr-s4);
}

.rr-hash {
  overflow-wrap: anywhere;
}

.rr-note {
  padding: var(--rr-s3);
  border-left: 4px solid var(--rr-amber);
  background: var(--rr-amber-tint);
  max-width: 72ch;
}

.rr-compare {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: var(--rr-s3);
  margin: 0 0 var(--rr-s4);
}

.rr-stamps {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s2);
}

.rr-figure {
  font-family: var(--rr-mono);
  font-variant-numeric: tabular-nums;
  font-size: 32px;
  font-weight: 700;
  line-height: 1.1;
}

.rr-skip {
  position: absolute;
  left: var(--rr-s3);
  top: var(--rr-s2);
  padding: var(--rr-s2) var(--rr-s3);
  background: var(--rr-paper);
  clip-path: inset(50%);
}

.rr-skip:focus {
  clip-path: none;
  z-index: 1;
}

.rr-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.rr-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--rr-s3);
  margin: 0 0 var(--rr-s4);
}

.rr-crack {
  display: block;
}

.rr-probes {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(256px, 1fr));
  gap: var(--rr-s2);
  margin: 0 0 var(--rr-s4);
  padding: 0;
  list-style: none;
}

.rr-probe-what {
  display: block;
  color: inherit;
  font-family: var(--rr-font);
  font-size: var(--rr-stamp);
  opacity: 0.8;
}

.rr-probe {
  display: block;
  height: 100%;
  gap: var(--rr-s2);
  width: 100%;
  min-height: var(--rr-touch);
  padding: var(--rr-s2) var(--rr-s3);
  border: 2px solid var(--rr-ink);
  border-radius: var(--rr-radius);
  background: var(--rr-paper);
  color: var(--rr-ink);
  font: inherit;
  font-family: var(--rr-mono);
  font-size: var(--rr-small);
  text-align: left;
  cursor: pointer;
}

.rr-probe[aria-pressed="true"] {
  background: var(--rr-ink);
  color: var(--rr-paper);
}

.rr-js .rr-crack-out .rr-off {
  display: none;
}

.rr-crack-out {
  min-width: 0;
}

.rr-jsonly {
  display: none;
}

.rr-js .rr-jsonly {
  display: revert;
}

.rr-js .rr-actions {
  display: flex;
}

.rr-js .rr-timer {
  display: flex;
  align-items: center;
  gap: var(--rr-s3);
}

.rr-js .rr-count {
  display: inline;
}

.rr-js .rr-reveal {
  display: none;
}

@media (max-width: 860px) {
  .rr-hero {
    grid-template-columns: 1fr;
    grid-template-areas: "head" "game" "bars";
    row-gap: var(--rr-s3);
    padding: var(--rr-s4) 0 var(--rr-s6);
  }

  .rr-cards, .rr-compare, .rr-stats {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 600px) {
  header {
    min-height: var(--rr-header-small);
    gap: var(--rr-s3);
  }

  .rr-brand {
    font-size: 0;
    gap: 0;
    min-height: calc(var(--rr-header-small) - 1px);
  }

  .rr-brand .rr-mark {
    width: 16px;
    height: 16px;
  }

  .rr-nav {
    gap: var(--rr-s2);
    font-size: 12px;
  }

  .rr-hero .rr-eyebrow, .rr-hint {
    display: none;
  }

  .rr-code {
    font-size: 13px;
  }

  .rr-cl {
    grid-template-columns: 3ch 1ch minmax(0, 1fr);
    padding: 0 var(--rr-s2);
    white-space: pre-wrap;
  }

  .rr-tx {
    overflow-wrap: anywhere;
  }

  .rr-bar-row {
    grid-template-columns: 48px minmax(0, 1fr) 6ch;
  }

  .rr-bar-stamp {
    grid-column-start: 2;
    grid-column-end: 4;
  }

  .rr-nav a {
    min-height: calc(var(--rr-header-small) - 1px);
  }

  h1 {
    font-size: var(--rr-h1-small);
  }

  h2 {
    font-size: 22px;
  }

  .rr-sub {
    font-size: var(--rr-body);
  }

  .rr-play {
    padding: var(--rr-s3);
  }

  .rr-actions {
    flex-direction: column;
    gap: var(--rr-s2);
  }

  .rr-btn {
    width: 100%;
    flex: none;
  }

  .rr-promise {
    font-size: 18px;
  }

  .rr-table thead {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }

  .rr-table, .rr-table tbody, .rr-table tr, .rr-table td, .rr-table th {
    display: block;
    width: 100%;
  }

  .rr-table tr {
    margin: 0 0 var(--rr-s3);
    border: 1px solid var(--rr-rule);
    border-radius: var(--rr-radius);
    background: var(--rr-paper);
  }

  .rr-table td, .rr-table th {
    border-bottom: 1px solid var(--rr-rule);
  }

  .rr-label {
    display: block;
    margin: 0 0 var(--rr-s1);
    color: var(--rr-muted);
    font-size: var(--rr-stamp);
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }
}

@media (prefers-reduced-motion: reduce) {
  .rr-tilt {
    animation: none;
  }

  * {
    transition: none !important;
    animation: none !important;
    scroll-behavior: auto !important;
  }
}
"""


def bar_rules(bars: Sequence[tuple[str, int, int]]) -> str:
    """One width rule per bar: ``(name, numerator, denominator)`` gives ``.rr-fill-<name>``."""
    out = []
    for name, numerator, denominator in bars:
        if not name.replace("-", "").isalnum() or denominator <= 0:
            raise ValueError("a bar needs a plain name and a positive total")
        out.append(f".rr-fill-{name} {{\n  width: {100 * numerator / denominator:.1f}%;\n}}\n")
    return "\n".join(out)


def stylesheet(bars: Sequence[tuple[str, int, int]] = ()) -> str:
    """The whole ``rr.css`` of a v2 site."""
    return css_variables() + "\n" + _RULES + ("\n" + bar_rules(bars) if bars else "")

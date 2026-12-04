"""The Stylesheet rules of the site (Requirement 23.6 as amended by 24.2, 24.3, 24.17 and 24.18).

Every colour, size and space is a ``var(--rr-...)`` of ``tokens2.py``. Light only. No font file,
import, URL or ``attr()`` is used (save the logo of ``.rr-mark``: one ``data:`` URL, which the Output_Scan
cuts out by its exact text), and no rule needs a slash or a backslash, because the scan reads
the Stylesheet as text. The widths of the bars are classes written from numbers by ``stylesheet``,
because a page may hold no ``style=`` attribute: ``.rr-fill-<name>`` for the named bars and
``.rr-pct-0`` to ``.rr-pct-100`` for the whole-percent segments of the charts.
"""

from __future__ import annotations

from typing import Sequence

from redrabbit.report.logo import MARK_URL
from redrabbit.report.tokens2 import css_variables

_RULES = """\
*, *::before, *::after {
  box-sizing: border-box;
}

html {
  color-scheme: dark;
  -webkit-text-size-adjust: 100%;
  text-size-adjust: 100%;
}

body {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  margin: 0;
  overflow-x: clip;
  color: var(--rr-ink);
  background: var(--rr-canvas);
  font-family: var(--rr-font);
  font-size: var(--rr-t-body);
  line-height: 1.55;
  font-variant-numeric: tabular-nums;
}

.rr-wrap {
  width: min(100% - 2 * var(--rr-pad), var(--rr-max));
  margin-inline: auto;
}

main.rr-wrap {
  flex: 1 0 auto;
}

.rr-top {
  background: var(--rr-canvas);
  border-bottom: 1px solid var(--rr-rule);
}

.rr-top-in {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-start;
  gap: 0 var(--rr-s5);
  min-height: calc(var(--rr-header) - 1px);
}

.rr-skip {
  position: absolute;
  left: var(--rr-s4);
  top: var(--rr-s2);
  z-index: 10;
  padding: var(--rr-s2) var(--rr-s3);
  background: var(--rr-ink);
  color: var(--rr-paper);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-ui);
  clip-path: inset(50%);
}

.rr-skip:focus {
  clip-path: none;
  outline: 2px solid var(--rr-focus);
  outline-offset: 2px;
}

.rr-brand {
  display: inline-flex;
  align-items: center;
  gap: var(--rr-s3);
  flex: none;
  min-height: var(--rr-touch);
  color: var(--rr-ink);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.02em;
  text-decoration: none;
}

.rr-mark {
  display: inline-block;
  flex: none;
  width: 18px;
  height: 18px;
  background-position: center;
  background-repeat: no-repeat;
  background-size: contain;
}

.rr-status {
  display: inline-flex;
  align-items: center;
  gap: var(--rr-s2);
  flex: none;
  margin-right: auto;
  padding: 3px 10px;
  border: 1px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-pill);
  color: var(--rr-ink-secondary);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  letter-spacing: 0.04em;
  line-height: 1.4;
  white-space: nowrap;
}

.rr-status-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: var(--rr-r-pill);
  background: var(--rr-bad);
}

.rr-nav {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 0 var(--rr-s5);
  min-width: 0;
  font-size: var(--rr-t-ui);
}

.rr-nav a {
  display: inline-flex;
  align-items: center;
  flex: none;
  min-height: var(--rr-touch);
  color: var(--rr-muted);
  text-decoration: none;
  white-space: nowrap;
  border-top: 2px solid transparent;
  border-bottom: 2px solid transparent;
}

.rr-nav a:hover {
  color: var(--rr-ink);
  border-bottom-color: var(--rr-rule-strong);
}

.rr-nav a:focus-visible {
  outline-offset: -3px;
}

.rr-nav a:active {
  background: var(--rr-surface);
}

.rr-nav a[aria-current="page"] {
  color: var(--rr-ink);
  font-weight: 600;
  border-bottom-color: var(--rr-ink);
}

.rr-nav a:last-child {
  color: var(--rr-ink);
  font-family: var(--rr-mono);
  font-size: 13px;
}

.rr-ext {
  display: inline-block;
  margin-left: var(--rr-s1);
  transform: rotate(-45deg);
  transition: transform var(--rr-fast) ease;
}

.rr-nav a:last-child:hover .rr-ext {
  transform: translate(1px, -1px) rotate(-45deg);
}

h1, h2, h3 {
  color: var(--rr-ink);
  font-family: var(--rr-font);
  font-weight: 600;
  text-wrap: balance;
}

h1 {
  max-width: 20ch;
  margin: 0 0 var(--rr-s4);
  font-size: var(--rr-t-h1);
  line-height: 1;
  letter-spacing: var(--rr-tight);
}

h2 {
  max-width: 17ch;
  margin: var(--rr-s7) 0 var(--rr-s4);
  font-size: var(--rr-t-h2);
  line-height: 1.05;
  letter-spacing: var(--rr-tight);
}

h3 {
  max-width: 44ch;
  margin: var(--rr-s5) 0 var(--rr-s2);
  font-size: var(--rr-t-h3);
  line-height: 1.27;
  letter-spacing: -0.01em;
}

p, ul, ol, dl {
  margin: 0 0 var(--rr-s4);
}

p, li, dd, blockquote {
  max-width: 68ch;
  text-wrap: pretty;
}

a {
  color: var(--rr-ink);
  text-decoration-thickness: 1px;
  text-underline-offset: 3px;
}

a:hover {
  text-decoration-thickness: 2px;
}

a:focus-visible, button:focus-visible, summary:focus-visible, select:focus-visible,
.rr-scroll:focus-visible, .rr-cmd:focus-visible, .rr-table-wrap:focus-visible {
  outline: 2px solid var(--rr-focus);
  outline-offset: 2px;
}

.rr-lines-code:focus-visible {
  outline: 2px solid var(--rr-focus);
  outline-offset: -3px;
}

code {
  padding: 0 var(--rr-s1);
  border-radius: var(--rr-r-kbd);
  background: var(--rr-surface);
  font-family: var(--rr-mono);
  font-size: 0.9em;
  overflow-wrap: anywhere;
}

kbd {
  display: inline-block;
  min-width: 20px;
  padding: 0 5px;
  border: 1px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-kbd);
  background: var(--rr-surface);
  color: var(--rr-ink);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  line-height: 18px;
  text-align: center;
}

blockquote {
  margin: 0 0 var(--rr-s4);
  padding: var(--rr-s3) var(--rr-s4);
  border-left: 3px solid var(--rr-ink);
  background: var(--rr-paper);
}

.rr-muted {
  color: var(--rr-muted);
}

.rr-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.rr-eyebrow {
  margin: 0 0 var(--rr-s2);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  letter-spacing: 0.08em;
  line-height: 1.3;
  text-transform: uppercase;
}

.rr-sub {
  max-width: 54ch;
  margin: 0 0 var(--rr-s5);
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-lead);
  line-height: 1.5;
}

.rr-section {
  padding: var(--rr-section) 0 0;
  border-top: 1px solid var(--rr-rule);
}

.rr-section > h2:first-child {
  margin-top: 0;
}

.rr-hero {
  display: grid;
  grid-template-columns: var(--rr-hero-left) var(--rr-hero-right);
  grid-template-areas: "head head" "bars game";
  grid-template-rows: auto;
  column-gap: var(--rr-s7);
  row-gap: var(--rr-s8);
  align-items: start;
  padding: var(--rr-s8) 0 0;
}

.rr-head {
  grid-area: head;
  min-width: 0;
}

.rr-bars {
  grid-area: bars;
  min-width: 0;
  padding: var(--rr-s4) var(--rr-s5);
  border: 1px solid var(--rr-rule);
  border-top: 1px solid var(--rr-rule);
  background: var(--rr-paper);
}

.rr-game {
  grid-area: game;
  min-width: 0;
}

.rr-hero-h1 {
  max-width: none;
  margin: 0 0 var(--rr-s4);
  font-size: var(--rr-t-hero);
  line-height: 0.96;
  letter-spacing: var(--rr-tight);
}

.rr-h1-a, .rr-h1-b {
  display: block;
}

.rr-hero-links {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-s2) var(--rr-s5);
  margin: 0;
  font-size: var(--rr-t-ui);
}

.rr-hero-links a {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  text-underline-offset: 4px;
}

.rr-hero-links a:hover {
  background: var(--rr-surface);
}

.rr-bar + .rr-bar {
  margin-top: var(--rr-s3);
  padding-top: var(--rr-s3);
  border-top: 1px solid var(--rr-rule);
}

.rr-bar h2 {
  margin: 0 0 var(--rr-s2);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-bar-row {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) 5.5ch 136px;
  align-items: center;
  gap: var(--rr-s2);
  margin: 0 0 var(--rr-s2);
  font-size: var(--rr-t-ui);
}

.rr-bar-label {
  color: var(--rr-muted);
}

.rr-bar-value {
  font-family: var(--rr-mono);
  font-weight: 700;
}

.rr-bar-note {
  margin: 0;
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-ui);
}

.rr-track {
  display: flex;
  height: 14px;
  overflow: hidden;
  border: 1px solid var(--rr-rule);
  background: var(--rr-viz-track);
}

.rr-seg {
  display: block;
  flex: none;
  height: 100%;
}

.rr-viz-baseline {
  background: var(--rr-viz-baseline);
}

.rr-viz-caught {
  background: var(--rr-viz-caught);
}

.rr-viz-reviewer {
  background: var(--rr-viz-reviewer);
}

.rr-viz-escaped {
  background: repeating-linear-gradient(135deg, var(--rr-viz-escaped) 0, var(--rr-viz-escaped) 5px,
    var(--rr-viz-escaped-hatch) 5px, var(--rr-viz-escaped-hatch) 9px);
}

.rr-viz-notrun {
  background: repeating-linear-gradient(0deg, var(--rr-viz-notrun) 0, var(--rr-viz-notrun) 3px,
    var(--rr-viz-notrun-hatch) 3px, var(--rr-viz-notrun-hatch) 6px);
}

.rr-viz-control {
  background: repeating-linear-gradient(90deg, var(--rr-viz-control) 0, var(--rr-viz-control) 4px,
    var(--rr-viz-control-hatch) 4px, var(--rr-viz-control-hatch) 6px);
}

.rr-stamp {
  display: inline-block;
  padding: 2px 7px;
  border: 1px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-ctrl);
  background: var(--rr-surface);
  color: var(--rr-ink);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-stamp);
  font-weight: 700;
  letter-spacing: 0.07em;
  line-height: 1.3;
  text-transform: uppercase;
  white-space: nowrap;
}

.rr-stamp-bad, .rr-stamp-good, .rr-stamp-wait, .rr-stamp-clean {
  border-width: 2px;
}

.rr-stamp-bad {
  border-style: solid;
  border-color: var(--rr-bad);
  background: var(--rr-bad-tint);
  color: var(--rr-bad);
}

.rr-stamp-good {
  border-style: solid;
  border-color: var(--rr-good);
  background: var(--rr-good-tint);
  color: var(--rr-good);
}

.rr-stamp-wait {
  border-style: dashed;
  border-color: var(--rr-wait);
  background: var(--rr-wait-tint);
  color: var(--rr-wait);
}

.rr-stamp-clean {
  border-style: dotted;
  border-color: var(--rr-clean);
  background: var(--rr-clean-tint);
  color: var(--rr-clean);
}

.rr-tilt {
  margin-inline: 2px var(--rr-s1);
  transform: rotate(var(--rr-tilt));
  animation: rr-settle var(--rr-settle) ease-out;
}

@keyframes rr-settle {
  from {
    transform: rotate(-3.5deg) scale(1.06);
  }
  to {
    transform: rotate(var(--rr-tilt)) scale(1);
  }
}

.rr-table .rr-stamp, .rr-drawer summary .rr-stamp {
  transform: none;
  animation: none;
}

.rr-play {
  padding: var(--rr-s5);
  border: 1px solid var(--rr-rule);
  border-top: 1px solid var(--rr-rule);
  background: var(--rr-paper);
}

.rr-play-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--rr-s2) var(--rr-s4);
  margin: 0 0 var(--rr-s3);
  padding: 0 0 var(--rr-s3);
  border-bottom: 1px solid var(--rr-rule);
}

.rr-play-head h2 {
  margin: 0;
  font-size: var(--rr-t-h3);
}

.rr-count {
  margin: 0 0 0 auto;
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-stamp);
  font-weight: 600;
  letter-spacing: 0.07em;
  text-transform: uppercase;
}

.rr-rail {
  gap: var(--rr-s1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.rr-step {
  width: 16px;
  height: 6px;
  background: var(--rr-viz-track);
}

.rr-step-now {
  background: var(--rr-ink);
}

.rr-step-ok {
  background: var(--rr-viz-caught);
}

.rr-step-miss {
  background: repeating-linear-gradient(135deg, var(--rr-viz-escaped) 0, var(--rr-viz-escaped) 3px,
    var(--rr-viz-escaped-hatch) 3px, var(--rr-viz-escaped-hatch) 5px);
}

.rr-play-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--rr-s3);
  margin: 0 0 var(--rr-s4);
}

.rr-hint {
  margin: 0;
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-ui);
}

.rr-timer {
  align-items: stretch;
  margin: 0;
  border: 1.5px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-ctrl);
  background: var(--rr-surface);
  font-family: var(--rr-mono);
  font-size: 13px;
}

.rr-start {
  min-height: 36px;
  padding: 0 var(--rr-s3);
  border: 0;
  border-right: 1px solid var(--rr-rule-strong);
  border-radius: 0;
  background: transparent;
  color: var(--rr-ink);
  font: inherit;
  font-weight: 600;
  cursor: pointer;
  transition: background-color var(--rr-fast) ease;
}

.rr-start:hover {
  background: var(--rr-surface-hover);
}

.rr-start:disabled {
  opacity: 0.45;
  cursor: default;
}

.rr-clock {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 52px;
  padding: 0 var(--rr-s2);
  font-weight: 700;
}

.rr-urgent {
  color: var(--rr-bad);
}

.rr-unit::after {
  content: "s";
}

.rr-round {
  margin: 0 0 var(--rr-s5);
  padding: 0 0 var(--rr-s5);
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
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-promise {
  max-width: none;
  margin: 0 0 var(--rr-s4);
  font-size: var(--rr-t-promise);
  font-weight: 500;
  line-height: 1.45;
  letter-spacing: -0.005em;
}

.rr-code {
  margin: 0 0 var(--rr-s4);
  border: 1px solid var(--rr-code-rule);
  background: var(--rr-code-bg);
  color: var(--rr-code-text);
}

.rr-code-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: var(--rr-s1) var(--rr-s3);
  max-width: none;
  margin: 0;
  padding: var(--rr-s2) var(--rr-s4);
  border-bottom: 1px solid var(--rr-code-rule);
  background: var(--rr-code-surface);
  color: var(--rr-code-gutter);
  font-family: var(--rr-mono);
  font-size: 12px;
}

.rr-code-path {
  color: var(--rr-code-text);
  overflow-wrap: anywhere;
}

.rr-lines-code {
  display: block;
  padding: var(--rr-s3) 0;
  overflow-x: auto;
  border-radius: 0;
  background: none;
  color: inherit;
  font-family: var(--rr-mono);
  font-size: var(--rr-t-code);
  line-height: 1.55;
  overflow-wrap: normal;
}

.rr-cl {
  display: grid;
  grid-template-columns: 4ch 2ch auto;
  gap: 0 var(--rr-s2);
  width: max-content;
  min-width: 100%;
  padding: 0 var(--rr-s4) 0 var(--rr-s3);
  white-space: pre;
}

.rr-ln {
  color: var(--rr-code-gutter);
  text-align: right;
  user-select: none;
}

.rr-tag {
  color: var(--rr-code-gutter);
  user-select: none;
}

.rr-cl-add {
  background: var(--rr-code-add-bg);
  box-shadow: inset 3px 0 0 var(--rr-code-add-bar);
  font-weight: 600;
}

.rr-cl-add .rr-tag {
  color: var(--rr-code-add-bar);
}

.rr-cl-del {
  background: var(--rr-code-del-bg);
  box-shadow: inset 3px 0 0 var(--rr-code-del-bar);
}

.rr-cl-del .rr-tag {
  color: var(--rr-code-del-bar);
}

.rr-cl-del .rr-tx {
  color: var(--rr-code-del-text);
  text-decoration: line-through;
}

.rr-cl-meta .rr-tx, .rr-cl-hunk .rr-tx {
  color: var(--rr-code-gutter);
}

.rr-actions {
  grid-template-columns: 1fr 1fr;
  gap: var(--rr-s3);
  margin: 0 0 var(--rr-s3);
}

.rr-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--rr-s2);
  min-height: var(--rr-touch);
  padding: 0 var(--rr-s5);
  border: 2px solid var(--rr-ink);
  border-radius: var(--rr-r-ctrl);
  font: inherit;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color var(--rr-fast) ease, box-shadow var(--rr-fast) ease, transform var(--rr-fast) ease;
}

.rr-btn:active, .rr-probe:active, .rr-btn-sm:active, .rr-start:active {
  transform: scale(0.98);
}

.rr-btn-ship {
  background: var(--rr-paper);
  color: var(--rr-ink);
}

.rr-btn-ship:hover {
  background: var(--rr-surface-hover);
  box-shadow: inset 0 0 0 1.5px var(--rr-ink);
}

.rr-btn-block {
  background: var(--rr-ink);
  color: var(--rr-paper);
}

.rr-btn-block:hover {
  background: var(--rr-ink-secondary);
}

.rr-btn-block kbd {
  border-color: var(--rr-paper);
  background: transparent;
  color: var(--rr-paper);
}

.rr-btn-ghost {
  background: var(--rr-paper);
  color: var(--rr-ink);
}

.rr-btn-ghost:hover {
  background: var(--rr-surface-hover);
}

.rr-btn:disabled {
  opacity: 0.45;
  cursor: default;
  box-shadow: none;
  transform: none;
}

.rr-btn.rr-picked:disabled {
  opacity: 1;
  box-shadow: inset 0 0 0 2px var(--rr-focus);
}

.rr-feedback {
  display: none;
  margin: var(--rr-s4) 0 0;
  padding: var(--rr-s4);
  border: 1px solid var(--rr-rule);
  border-left: 4px solid var(--rr-ink);
  background: var(--rr-surface);
}

.rr-right .rr-feedback {
  border-left-color: var(--rr-good);
}

.rr-wrong .rr-feedback {
  border-left-color: var(--rr-bad);
}

.rr-feedback p {
  margin: 0 0 var(--rr-s2);
}

.rr-feedback blockquote {
  font-size: var(--rr-t-ui);
}

.rr-js .rr-feedback {
  display: none;
}

.rr-js .rr-done .rr-feedback {
  display: block;
}

.rr-yours {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s3);
  font-weight: 600;
}

.rr-yours [hidden] {
  display: none;
}

.rr-truth {
  max-width: none;
}

.rr-reveal {
  margin: 0 0 var(--rr-s3);
  border: 1px solid var(--rr-rule);
  background: var(--rr-surface);
}

.rr-result {
  padding: var(--rr-s5);
  border: 2px solid var(--rr-ink);
  background: var(--rr-paper);
}

.rr-result[hidden] {
  display: none;
}

.rr-result:focus-visible {
  outline: 2px solid var(--rr-focus);
  outline-offset: 2px;
}

.rr-result .rr-figure {
  font-size: 28px;
}

.rr-result-go {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s4);
  margin: 0;
}

.rr-lines {
  margin: 0 0 var(--rr-s4);
  padding: 0;
  list-style: none;
}

.rr-lines li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s2);
  max-width: none;
  padding: var(--rr-s2) 0;
  border-top: 1px solid var(--rr-rule);
}

.rr-lines li:first-child {
  border-top: 0;
}

.rr-ledger {
  border: 1px solid var(--rr-rule);
  border-top: 1px solid var(--rr-rule);
  background: var(--rr-paper);
}

.rr-ledger li {
  display: block;
  padding: var(--rr-s3) var(--rr-s4) var(--rr-s3) 156px;
}

.rr-ledger li > b {
  display: inline-block;
  width: 140px;
  margin-left: -140px;
}

.rr-ledger li > .rr-stamp {
  margin-left: var(--rr-s2);
}

.rr-ledger .rr-ledger-wait {
  box-shadow: inset 4px 0 0 var(--rr-wait);
  background: var(--rr-wait-tint);
}

.rr-protocol, .rr-cards, .rr-kpis, .rr-meta-strip {
  display: grid;
  gap: 1px;
  border: 1px solid var(--rr-rule);
  background: var(--rr-rule);
}

.rr-protocol {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border-top: 1px solid var(--rr-rule);
}

.rr-protocol-cell {
  padding: var(--rr-s5);
  background: var(--rr-paper);
}

.rr-protocol-cell p {
  margin: 0 0 var(--rr-s3);
  font-size: var(--rr-t-ui);
}

.rr-protocol-cell p:last-child {
  margin: 0;
  color: var(--rr-ink-secondary);
}

.rr-cards {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border-top: 1px solid var(--rr-rule);
}

.rr-card {
  display: flex;
  flex-direction: column;
  gap: var(--rr-s3);
  padding: var(--rr-s5);
  background: var(--rr-paper);
}

.rr-card-h {
  display: flex;
  align-items: baseline;
  gap: var(--rr-s3);
  margin: 0;
}

.rr-card-n {
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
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
  max-width: none;
  padding: var(--rr-s2) 0;
  border-top: 1px solid var(--rr-rule);
  font-size: var(--rr-t-ui);
}

.rr-val {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s2);
  font-family: var(--rr-mono);
  font-weight: 600;
}

.rr-go {
  margin: auto 0 0;
  padding-top: var(--rr-s2);
}

.rr-go a {
  display: inline-flex;
  align-items: center;
  min-height: 44px;
  font-weight: 600;
  text-underline-offset: 4px;
}

.rr-go a:hover {
  background: var(--rr-surface-hover);
}

.rr-dossier-head {
  margin: 0;
  padding: var(--rr-s8) 0 var(--rr-s6);
  border-bottom: 1px solid var(--rr-rule);
}

/* Issue 5: the first section after a dossier header keeps one hairline (the header's) and a tight gap. */
.rr-dossier-head + .rr-section {
  padding-top: var(--rr-s6);
  border-top: 0;
}

/* drill.html: the first section follows the header directly, with no second rule and no band. */
.rr-dossier-head.rr-drill-head {
  margin-bottom: 0;
}

.rr-section.rr-drill-first {
  padding-top: var(--rr-s4);
  border-top: 0;
}

.rr-dossier-head .rr-sub {
  max-width: 64ch;
}

.rr-meta-strip {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: 0 0 var(--rr-s3);
}

.rr-meta-strip > div {
  min-width: 0;
  padding: var(--rr-s3) var(--rr-s4);
  background: var(--rr-paper);
}

.rr-meta-strip dt {
  margin: 0 0 var(--rr-s1);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-meta-strip dd {
  margin: 0;
  font-family: var(--rr-mono);
  font-size: var(--rr-t-code);
  overflow-wrap: anywhere;
}

.rr-meta-strip code {
  padding: 0;
  background: none;
  font-size: inherit;
}

.rr-pins {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-s2);
  max-width: none;
  margin: 0;
}

.rr-pin {
  display: inline-flex;
  align-items: center;
  gap: var(--rr-s2);
  max-width: 100%;
  padding: 2px 6px;
  border: 1px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-ctrl);
  background: var(--rr-surface);
  color: var(--rr-ink);
  font-family: var(--rr-mono);
  font-size: 12px;
  text-decoration: none;
  white-space: nowrap;
}

a.rr-pin {
  min-height: 28px;
}

a.rr-pin:hover {
  border-color: var(--rr-ink);
  background: var(--rr-surface-hover);
}

.rr-pin-role {
  color: var(--rr-muted);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}

.rr-pin code {
  padding: 0;
  background: none;
  font-size: inherit;
}

.rr-kpis {
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  margin: 0 0 var(--rr-s4);
  border-top: 1px solid var(--rr-rule);
}

.rr-kpi {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: var(--rr-s5);
  background: var(--rr-paper);
}

.rr-kpi-wait {
  box-shadow: inset 0 3px 0 var(--rr-wait);
}

.rr-kpi-bad {
  box-shadow: inset 0 3px 0 var(--rr-bad);
}

.rr-figure {
  max-width: none;
  margin: 0 0 var(--rr-s2);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-figure);
  font-variant-numeric: tabular-nums;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.08;
}

.rr-kpi .rr-figure {
  font-size: 28px;
}

.rr-kpi-foot {
  max-width: none;
  margin: auto 0 0;
  padding-top: var(--rr-s2);
  color: var(--rr-ink-secondary);
  font-size: 13px;
}

.rr-note-plain {
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-ui);
}

.rr-chart-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: var(--rr-s5);
  align-items: start;
  margin: var(--rr-s5) 0 0;
}

.rr-chart-grid > .rr-kpis {
  margin: 0;
}

.rr-chart {
  margin: 0 0 var(--rr-s5);
  padding: var(--rr-s5);
  border: 1px solid var(--rr-rule);
  border-top: 1px solid var(--rr-rule);
  background: var(--rr-paper);
}

.rr-chart-grid .rr-chart {
  margin: 0;
}

.rr-chart figcaption h3 {
  margin: 0 0 var(--rr-s3);
}

.rr-legend {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-s2) var(--rr-s4);
  margin: 0 0 var(--rr-s3);
  padding: 0;
  list-style: none;
  font-family: var(--rr-mono);
  font-size: 12px;
}

.rr-legend li {
  display: inline-flex;
  align-items: center;
  gap: var(--rr-s2);
}

.rr-swatch {
  display: inline-block;
  width: 14px;
  height: 14px;
  border: 1px solid var(--rr-rule);
}

.rr-chart-rows {
  margin: 0;
  padding: 0;
  list-style: none;
}

.rr-chart-row {
  display: grid;
  grid-template-columns: 200px minmax(0, 1fr) minmax(0, 260px);
  align-items: center;
  gap: var(--rr-s4);
  max-width: none;
  padding: var(--rr-s3) 0;
  border-top: 1px solid var(--rr-rule);
}

.rr-chart-row .rr-track {
  height: 18px;
}

.rr-chart-label {
  display: flex;
  flex-direction: column;
  font-size: var(--rr-t-ui);
  font-weight: 600;
}

.rr-chart-sub {
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: 12px;
  font-weight: 400;
}

.rr-chart-num {
  font-family: var(--rr-mono);
  font-size: 12.5px;
}

.rr-chart-method {
  max-width: none;
  margin: var(--rr-s4) 0 0;
  padding-top: var(--rr-s3);
  border-top: 1px solid var(--rr-rule);
  color: var(--rr-ink-secondary);
  font-size: 13.5px;
}

.rr-method {
  padding: var(--rr-s5);
  border: 1px solid var(--rr-rule);
  border-left: 4px solid var(--rr-ink);
  background: var(--rr-paper);
}

.rr-method h3 {
  margin: 0 0 var(--rr-s3);
}

.rr-rules {
  margin: 0;
}

.rr-rules dt {
  margin: var(--rr-s3) 0 var(--rr-s1);
}

.rr-rules dt:first-child {
  margin-top: 0;
}

.rr-rules dd {
  margin: 0;
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-ui);
}

.rr-compare-bar {
  flex-wrap: wrap;
  align-items: flex-end;
  gap: var(--rr-s4);
  padding: var(--rr-s4) var(--rr-s5);
  border: 1px solid var(--rr-rule);
  border-bottom: 0;
  background: var(--rr-surface);
}

.rr-picker {
  display: flex;
  flex-direction: column;
  gap: var(--rr-s1);
  margin: 0;
}

.rr-picker label {
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-select {
  min-width: 200px;
  min-height: 44px;
  padding: var(--rr-s2) var(--rr-s3);
  border: 1.5px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-ctrl);
  background: var(--rr-paper);
  color: var(--rr-ink);
  font-family: var(--rr-mono);
  font-size: 13.5px;
  font-weight: 600;
}

.rr-select:hover {
  border-color: var(--rr-ink);
}

.rr-vs {
  padding-bottom: var(--rr-s3);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: 13px;
}

.rr-btn-sm {
  min-height: 44px;
  margin-left: auto;
  padding: 0 14px;
  border: 1.5px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-ctrl);
  background: var(--rr-paper);
  color: var(--rr-ink);
  font-family: var(--rr-mono);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color var(--rr-fast) ease, transform var(--rr-fast) ease;
}

.rr-btn-sm:hover {
  border-color: var(--rr-ink);
  background: var(--rr-surface-hover);
}

.rr-btn-sm[aria-pressed="true"] {
  border-color: var(--rr-ink);
  background: var(--rr-ink);
  color: var(--rr-paper);
}

.rr-btn-sm:disabled {
  opacity: 0.45;
  cursor: default;
  transform: none;
}

.rr-compare-summary {
  max-width: none;
  margin: 0;
  padding: var(--rr-s3) var(--rr-s5);
  border: 1px solid var(--rr-rule);
  border-bottom: 0;
  background: var(--rr-paper);
  font-family: var(--rr-mono);
  font-size: 13.5px;
}

.rr-js .rr-col-off {
  display: none;
}

.rr-table-wrap {
  margin: 0 0 var(--rr-s5);
  overflow-x: auto;
}

.rr-table {
  width: 100%;
  margin: 0 0 var(--rr-s5);
  border: 1px solid var(--rr-rule);
  border-collapse: collapse;
  background: var(--rr-paper);
  font-size: var(--rr-t-ui);
}

.rr-table-wrap .rr-table {
  margin: 0;
}

.rr-table th, .rr-table td {
  padding: var(--rr-s3) var(--rr-s4);
  border-bottom: 1px solid var(--rr-rule);
  text-align: left;
  vertical-align: top;
}

.rr-table thead th {
  background: var(--rr-surface);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  white-space: nowrap;
}

.rr-table tbody th {
  font-weight: 600;
}

.rr-cmp tbody tr:hover {
  background: var(--rr-surface);
}

.rr-table .rr-row-delta, .rr-cmp tbody tr.rr-row-delta:hover {
  background: var(--rr-bad-tint);
}

.rr-row-delta > th:first-child {
  box-shadow: inset 4px 0 0 var(--rr-bad);
}

.rr-table .rr-row-wait {
  background: var(--rr-wait-tint);
}

.rr-row-wait > th:first-child {
  box-shadow: inset 4px 0 0 var(--rr-wait);
}

.rr-evidence {
  font-family: var(--rr-mono);
  font-size: 13px;
  white-space: nowrap;
}

.rr-evidence a {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
}

.rr-reason {
  display: inline-block;
  margin-top: var(--rr-s1);
  color: var(--rr-wait);
  font-size: 12.5px;
}

.rr-label {
  display: none;
}

.rr-hash {
  overflow-wrap: anywhere;
  word-break: break-all;
}

.rr-drawer {
  margin: 0 0 var(--rr-s2);
  border: 1px solid var(--rr-rule);
  background: var(--rr-paper);
}

.rr-drawer[open] {
  border-color: var(--rr-ink);
}

.rr-drawer summary, .rr-reveal summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  justify-content: flex-start;
  gap: var(--rr-s2) var(--rr-s3);
  min-height: var(--rr-touch);
  padding: var(--rr-s3) var(--rr-s4);
  font-weight: 600;
  list-style: none;
  cursor: pointer;
}

.rr-drawer summary::-webkit-details-marker, .rr-reveal summary::-webkit-details-marker {
  display: none;
}

.rr-drawer summary::before, .rr-reveal summary::before {
  content: "▸";
  display: inline-block;
  flex: none;
  color: var(--rr-muted);
  transition: transform var(--rr-fast) ease;
}

.rr-drawer[open] > summary::before, .rr-reveal[open] > summary::before {
  transform: rotate(90deg);
}

.rr-drawer summary:hover, .rr-reveal summary:hover {
  background: var(--rr-surface-hover);
}

.rr-drawer summary:focus-visible, .rr-reveal summary:focus-visible {
  outline-offset: -3px;
}

.rr-sum-t {
  flex: 1 1 280px;
  min-width: 0;
}

.rr-sum-s {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s2);
  font-family: var(--rr-mono);
}

.rr-drawer > div, .rr-reveal > div {
  padding: var(--rr-s4);
  border-top: 1px solid var(--rr-rule);
  background: var(--rr-canvas);
}

.rr-drawer > div > .rr-code {
  margin-bottom: var(--rr-s3);
}

.rr-spoiler {
  margin-top: var(--rr-s4);
}

.rr-spoiler .rr-table {
  margin: 0;
}

.rr-refusal {
  padding: var(--rr-s5);
  border: 2px dashed var(--rr-wait);
  border-left: 6px solid var(--rr-wait);
  background: var(--rr-wait-tint);
}

.rr-refusal h3 {
  max-width: none;
  margin-top: 0;
}

.rr-dl dt {
  margin: var(--rr-s3) 0 var(--rr-s1);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-dl dd {
  margin: 0;
}

.rr-quote {
  max-width: 88ch;
  padding: var(--rr-s3);
  border-left: 3px solid var(--rr-wait);
  background: var(--rr-paper);
  font-family: var(--rr-mono);
  font-size: 13px;
  overflow-wrap: anywhere;
}

.rr-gap {
  display: flex;
  gap: var(--rr-s3);
  padding: var(--rr-s3) var(--rr-s4);
  border: 1px dashed var(--rr-rule-strong);
  background: var(--rr-paper);
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-ui);
}

.rr-gap-mark {
  color: var(--rr-muted);
  font-family: var(--rr-mono);
}

.rr-note {
  max-width: 72ch;
  padding: var(--rr-s3) var(--rr-s4);
  border-left: 4px solid var(--rr-wait);
  background: var(--rr-wait-tint);
  font-size: var(--rr-t-ui);
}

.rr-next-dossier {
  margin: var(--rr-s7) 0 0;
  padding-top: var(--rr-s5);
  border-top: 1px solid var(--rr-rule);
}

.rr-next-dossier a {
  display: inline-flex;
  align-items: center;
  min-height: 44px;
  font-weight: 600;
  text-underline-offset: 4px;
}

.rr-crack-bar {
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--rr-s3);
  margin: 0 0 var(--rr-s3);
  padding: var(--rr-s3) var(--rr-s4);
  border: 1px solid var(--rr-rule);
  background: var(--rr-surface);
}

.rr-crack-read {
  margin: 0;
  font-family: var(--rr-mono);
  font-size: 13.5px;
}

.rr-crack-read [hidden] {
  display: none;
}

.rr-crack-tools {
  display: flex;
  gap: var(--rr-s2);
  margin: 0;
}

.rr-crack-tools .rr-btn-sm {
  margin-left: 0;
}

.rr-probe-group {
  margin: 0 0 var(--rr-s4);
}

.rr-probes {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--rr-s2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.rr-probes li {
  max-width: none;
}

.rr-probe {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr);
  gap: var(--rr-s1) 10px;
  align-items: start;
  width: 100%;
  height: 100%;
  align-content: start;
  min-height: 56px;
  padding: 10px var(--rr-s3);
  border: 1.5px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-ctrl);
  background: var(--rr-paper);
  color: var(--rr-ink);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background-color var(--rr-fast) ease, transform var(--rr-fast) ease;
}

.rr-probe:hover {
  border-color: var(--rr-ink);
  background: var(--rr-surface-hover);
  box-shadow: inset 0 0 0 1.5px var(--rr-ink);
}

.rr-check {
  position: relative;
  grid-row-start: 1;
  grid-row-end: 3;
  width: 16px;
  height: 16px;
  margin-top: 2px;
  border: 1.5px solid currentColor;
  border-radius: var(--rr-r-ctrl);
}

.rr-probe-id {
  font-family: var(--rr-mono);
  font-size: 13px;
  font-weight: 700;
  overflow-wrap: anywhere;
}

.rr-probe-what {
  grid-column-start: 2;
  color: var(--rr-muted);
  font-size: 12.5px;
  line-height: 1.35;
}

.rr-probe[aria-pressed="true"] {
  border-color: var(--rr-ink);
  background: var(--rr-ink);
  color: var(--rr-paper);
}

.rr-probe[aria-pressed="true"]:hover {
  background: var(--rr-ink-secondary);
  box-shadow: inset 0 0 0 1.5px var(--rr-paper);
}

.rr-probe[aria-pressed="true"]:focus-visible {
  outline-color: var(--rr-focus);
}

.rr-probe[aria-pressed="true"] .rr-probe-what {
  color: var(--rr-paper);
}

.rr-probe[aria-pressed="true"] .rr-check::after {
  content: "";
  position: absolute;
  left: 4px;
  top: 0;
  width: 5px;
  height: 10px;
  border-right: 2px solid currentColor;
  border-bottom: 2px solid currentColor;
  transform: rotate(45deg);
}

.rr-js .rr-crack-out .rr-off {
  display: none;
}

.rr-crack-out {
  min-width: 0;
}

.rr-jump ul {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-s1) var(--rr-s4);
  max-width: none;
  margin: 0;
  padding: var(--rr-s3) 0 0;
  list-style: none;
  font-family: var(--rr-mono);
  font-size: 13px;
}

.rr-jump a {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
}

.rr-cmd {
  margin: 0 0 var(--rr-s4);
  overflow-x: auto;
  border: 1px solid var(--rr-code-rule);
  background: var(--rr-code-bg);
  color: var(--rr-code-text);
}

.rr-cmd:focus-visible {
  outline-color: var(--rr-focus);
}

.rr-cmd-head {
  position: sticky;
  left: 0;
  max-width: none;
  margin: 0;
  padding: var(--rr-s2) var(--rr-s4);
  border-bottom: 1px solid var(--rr-code-rule);
  background: var(--rr-code-surface);
  color: var(--rr-code-gutter);
  font-family: var(--rr-mono);
  font-size: 12px;
}

.rr-pre {
  margin: 0 0 var(--rr-s4);
  padding: var(--rr-s4);
  overflow-x: auto;
  background: var(--rr-code-bg);
  color: var(--rr-code-text);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-code);
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.rr-cmd-pre {
  margin: 0;
  width: auto;
  min-width: 100%;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: all;
}

.rr-defs {
  display: grid;
  gap: 1px;
  border: 1px solid var(--rr-rule);
  background: var(--rr-rule);
}

.rr-defs > div {
  display: grid;
  grid-template-columns: minmax(120px, 200px) minmax(0, 1fr);
  gap: var(--rr-s4);
  padding: var(--rr-s3) var(--rr-s4);
  background: var(--rr-paper);
}

.rr-defs dt, .rr-defs dd {
  margin: 0;
  font-size: var(--rr-t-ui);
}

.rr-trail {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 var(--rr-s5);
}

.rr-trail-group h3 {
  margin-top: var(--rr-s4);
}

.rr-files {
  margin: 0;
  padding: 0;
  list-style: none;
}

.rr-files li {
  max-width: none;
  padding: var(--rr-s1) 0;
  border-top: 1px solid var(--rr-rule);
  font-size: 13px;
}

.rr-powers {
  margin-top: var(--rr-s5);
  padding: var(--rr-s4) var(--rr-s5);
  border: 1px solid var(--rr-rule);
  border-left: 4px solid var(--rr-ink);
  background: var(--rr-paper);
}

.rr-powers p:last-child {
  margin: 0;
}

.rr-foot {
  border-top: 1px solid var(--rr-rule);
  background: var(--rr-paper);
}

.rr-foot-in {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--rr-s2) var(--rr-s5);
  padding: var(--rr-s5) 0;
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: 12px;
}

.rr-foot-in p {
  margin: 0;
}

.rr-foot-links {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-s4);
}

.rr-foot-links a {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
}

.rr-jsonly {
  display: none;
}

.rr-js .rr-jsonly {
  display: revert;
}

.rr-js .rr-actions {
  display: grid;
}

.rr-js .rr-timer, .rr-js .rr-rail, .rr-js .rr-compare-bar, .rr-js .rr-crack-bar {
  display: flex;
}

.rr-js .rr-timer[hidden] {
  display: none;
}

.rr-js .rr-nojs {
  display: none;
}

.rr-js .rr-reveal {
  display: none;
}

.rr-head .rr-eyebrow {
  display: inline-block;
  max-width: none;
  margin: 0 0 var(--rr-s5);
  padding: 6px 10px;
  border: 1px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-ctrl);
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-stamp);
}

.rr-h1-b {
  color: var(--rr-dim);
}

.rr-h1-hot {
  color: var(--rr-bad);
}

.rr-hero-links {
  gap: var(--rr-s3);
}

.rr-hero-links a, .rr-cta a {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: var(--rr-touch);
  padding: 0 var(--rr-s5);
  border: 1px solid var(--rr-rule-strong);
  border-radius: var(--rr-r-pill);
  font-size: 15px;
  font-weight: 600;
  text-decoration: none;
}

.rr-hero-links .rr-link-main, .rr-cta .rr-link-main {
  border-color: var(--rr-bad);
  background: var(--rr-bad);
  color: var(--rr-canvas);
}

.rr-hero-links .rr-link-main:hover, .rr-cta .rr-link-main:hover {
  border-color: var(--rr-ink);
  background: var(--rr-ink);
  color: var(--rr-canvas);
}

.rr-hero-links .rr-link-quiet, .rr-cta .rr-link-quiet {
  background: transparent;
  color: var(--rr-ink);
}

.rr-hero-links .rr-link-quiet:hover, .rr-cta .rr-link-quiet:hover {
  background: var(--rr-surface-hover);
}

.rr-btn, .rr-btn-sm, .rr-select {
  border-radius: var(--rr-r-btn);
}

.rr-faint {
  color: var(--rr-faint);
}

.rr-protocol {
  margin-top: var(--rr-section);
  border-top: 1px solid var(--rr-rule);
}

.rr-protocol-cell {
  padding: var(--rr-s6);
}

.rr-protocol-cell h3 {
  margin: 0 0 var(--rr-s4);
}

.rr-protocol-cell p {
  font-size: 15px;
  line-height: 1.55;
}

.rr-card {
  padding: var(--rr-s6);
}

.rr-card-h {
  flex-direction: column;
  gap: var(--rr-s3);
}

.rr-numbers {
  display: block;
}

.rr-big {
  max-width: none;
  margin: 0;
  font-family: var(--rr-font);
  font-size: var(--rr-t-big);
  font-weight: 600;
  letter-spacing: -0.04em;
  line-height: 1;
}

.rr-big-note {
  margin: var(--rr-s3) 0 var(--rr-s7);
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-ui);
}

.rr-fracs {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: var(--rr-s5);
  margin: 0 0 var(--rr-s7);
  padding: 0;
  list-style: none;
}

.rr-fracs li {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--rr-s2);
  max-width: none;
}

.rr-frac-n {
  font-family: var(--rr-mono);
  font-size: 28px;
  font-weight: 700;
  line-height: 1.1;
}

.rr-frac-good .rr-frac-n {
  color: var(--rr-good);
}

.rr-frac-bad .rr-frac-n {
  color: var(--rr-bad);
}

.rr-frac-l {
  color: var(--rr-muted);
  font-size: var(--rr-t-ui);
}

.rr-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  margin: 0;
  border-top: 1px solid var(--rr-rule);
  border-bottom: 1px solid var(--rr-rule);
}

.rr-stat {
  display: flex;
  flex-direction: column-reverse;
  gap: var(--rr-s2);
  padding: var(--rr-s5) var(--rr-s5);
  border-left: 1px solid var(--rr-rule);
}

.rr-stat:first-child {
  padding-left: 0;
  border-left: 0;
}

.rr-stat-n {
  margin: 0;
  font-family: var(--rr-mono);
  font-size: var(--rr-t-figure);
  font-weight: 600;
  line-height: 1.1;
}

.rr-stat-bad .rr-stat-n {
  color: var(--rr-bad);
}

.rr-stat-l {
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-rabbits {
  margin: 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--rr-rule);
}

.rr-rabbit {
  display: grid;
  grid-template-columns: minmax(0, 1fr) calc(3 * var(--rr-tile-w) + 2 * var(--rr-s2));
  gap: var(--rr-s4) var(--rr-s6);
  align-items: center;
  max-width: none;
  padding: var(--rr-s5) 0;
  border-bottom: 1px solid var(--rr-rule);
}

.rr-rabbit-p {
  max-width: 60ch;
  margin: 0;
  font-size: var(--rr-t-promise);
  font-weight: 500;
}

.rr-rabbit-d {
  margin: var(--rr-s1) 0 0;
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-tiles {
  display: flex;
  gap: var(--rr-s2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.rr-tile {
  display: flex;
  flex-direction: column;
  gap: var(--rr-s1);
  width: var(--rr-tile-w);
  min-height: 64px;
  padding: var(--rr-s2) var(--rr-s3);
  border: 2px solid var(--rr-rule-strong);
  background: var(--rr-paper);
  color: var(--rr-ink);
}

.rr-tile-gate {
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.rr-tile-word {
  font-family: var(--rr-mono);
  font-size: var(--rr-t-stamp);
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}

.rr-tile-caught {
  border-color: var(--rr-good);
  background: var(--rr-good);
  color: var(--rr-canvas);
}

.rr-tile-escaped {
  border-color: var(--rr-bad);
  background: var(--rr-bad);
  color: var(--rr-canvas);
}

.rr-tile-dnr {
  border-style: dashed;
  border-color: var(--rr-wait);
  background: repeating-linear-gradient(135deg, var(--rr-wait-tint) 0, var(--rr-wait-tint) 6px,
    var(--rr-paper) 6px, var(--rr-paper) 12px);
  color: var(--rr-wait);
}

.rr-final {
  padding: var(--rr-section) 0;
  border-top: 1px solid var(--rr-rule);
}

.rr-final h2 {
  max-width: none;
  margin: 0 0 var(--rr-s6);
  font-size: var(--rr-t-final);
  line-height: 1;
  letter-spacing: -0.035em;
}

.rr-cta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-s3);
  margin: 0;
}

.rr-band .rr-numbers {
  margin-top: var(--rr-s6);
  padding: var(--rr-s6);
  border: 1px solid var(--rr-rule);
  background: var(--rr-paper);
}

.rr-frac-plain .rr-frac-n {
  color: var(--rr-ink);
}

@media (max-width: 1024px) {
  .rr-hero {
    column-gap: var(--rr-s6);
  }

  .rr-meta-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rr-probes {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .rr-chart-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 860px) {
  .rr-hero {
    grid-template-columns: 1fr;
    grid-template-areas: "head" "game" "bars";
    row-gap: var(--rr-s5);
    padding: var(--rr-s5) 0 var(--rr-s4);
  }

  .rr-cards, .rr-protocol, .rr-trail {
    grid-template-columns: 1fr;
  }

  .rr-rabbit {
    grid-template-columns: minmax(0, 1fr);
  }
  .rr-probes {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rr-chart-row {
    grid-template-columns: 1fr;
    gap: var(--rr-s2);
  }

  .rr-chart-label {
    flex-direction: row;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: var(--rr-s2);
  }
}

@media (max-width: 640px) {
  .rr-wrap {
    width: min(100% - 2 * var(--rr-pad-small), var(--rr-max));
  }

  .rr-top-in {
    gap: 0 var(--rr-s3);
    min-height: calc(var(--rr-header-small) - 1px);
  }

  .rr-brand {
    gap: 0;
    min-width: 24px;
    min-height: calc(var(--rr-header-small) - 1px);
  }

  .rr-brand-text {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }

  .rr-nav {
    flex-basis: 100%;
    justify-content: flex-start;
    gap: 0 var(--rr-s4);
    font-size: 12px;
  }

  .rr-nav a {
    min-height: 44px;
  }

  .rr-nav a:last-child {
    font-size: 11.5px;
  }

  h1 {
    font-size: var(--rr-t-h1-small);
    line-height: 1;
  }

  h2 {
    margin-top: var(--rr-s6);
    font-size: var(--rr-t-h2-small);
  }

  h3 {
    font-size: 16px;
  }

  .rr-hero-h1 {
    font-size: var(--rr-t-hero-small);
    line-height: 0.98;
  }

  .rr-sub {
    font-size: var(--rr-t-body);
    line-height: 1.45;
  }

  .rr-hero-links a {
    min-height: 44px;
  }

  .rr-bars, .rr-play, .rr-chart, .rr-method, .rr-refusal, .rr-result {
    padding: var(--rr-s4);
  }

  .rr-bar-row {
    grid-template-columns: 44px minmax(0, 1fr) 5.5ch;
    gap: 6px var(--rr-s2);
  }

  .rr-bar-stamp {
    grid-column-start: 2;
    grid-column-end: 4;
  }

  .rr-bar-stamp:empty {
    display: none;
  }

  .rr-play-bar {
    flex-direction: column;
    align-items: stretch;
  }

  .rr-start {
    flex: 1 1 auto;
    min-height: var(--rr-touch);
  }

  .rr-promise {
    font-size: 16px;
    line-height: 1.42;
  }

  .rr-lines-code {
    font-size: var(--rr-t-code-small);
  }

  .rr-cl {
    grid-template-columns: 3ch 1.5ch minmax(0, 1fr);
    width: auto;
    padding: 0 var(--rr-s2);
    white-space: pre-wrap;
  }

  .rr-tx {
    overflow-wrap: anywhere;
  }

  .rr-js .rr-actions {
    grid-template-columns: 1fr;
    gap: var(--rr-s2);
  }

  .rr-btn {
    width: 100%;
  }

  .rr-result .rr-figure {
    font-size: 22px;
  }

  .rr-figure {
    font-size: var(--rr-t-figure-small);
  }

  .rr-kpis {
    grid-template-columns: 1fr;
  }

  .rr-kpi, .rr-card, .rr-protocol-cell {
    padding: var(--rr-s4);
  }

  .rr-dossier-head {
    margin-bottom: 0;
    padding: var(--rr-s6) 0 var(--rr-s5);
  }

  .rr-meta-strip > div {
    padding: 10px var(--rr-s3);
  }

  .rr-meta-strip dd {
    font-size: 12.5px;
  }

  .rr-compare-bar {
    flex-direction: column;
    align-items: stretch;
    gap: var(--rr-s3);
    padding: var(--rr-s3);
  }

  .rr-select, .rr-btn-sm {
    width: 100%;
    min-height: var(--rr-touch);
    margin-left: 0;
    font-size: 14px;
  }

  .rr-vs {
    padding: 0;
  }

  .rr-compare-summary {
    padding: 10px var(--rr-s3);
    font-size: 13px;
  }

  .rr-crack-tools {
    width: 100%;
  }

  .rr-crack-tools .rr-btn-sm {
    flex: 1 1 0;
  }

  .rr-probes {
    grid-template-columns: 1fr;
  }

  .rr-defs > div {
    grid-template-columns: 1fr;
    gap: var(--rr-s1);
  }

  .rr-table-wrap {
    overflow-x: visible;
  }

  .rr-table {
    border: 0;
    background: none;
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
    background: var(--rr-paper);
  }

  .rr-table td, .rr-table th {
    padding: 10px var(--rr-s3);
  }

  .rr-js .rr-table .rr-col-off {
    display: none;
  }

  .rr-evidence {
    white-space: normal;
  }

  .rr-label {
    display: block;
    margin: 0 0 var(--rr-s1);
    color: var(--rr-muted);
    font-family: var(--rr-mono);
    font-size: var(--rr-t-micro);
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }

  .rr-ledger li {
    padding: var(--rr-s3);
  }

  .rr-ledger li > b {
    display: block;
    width: auto;
    margin-left: 0;
  }

  .rr-kpi .rr-figure {
    font-size: 22px;
  }

  .rr-foot-in {
    flex-direction: column;
    align-items: flex-start;
  }
}

@media (max-width: 640px) {
  .rr-section {
    padding-top: var(--rr-section-small);
  }

  .rr-section.rr-drill-first {
    padding-top: var(--rr-s4);
  }

  .rr-protocol {
    margin-top: var(--rr-section-small);
  }

  .rr-final {
    padding: var(--rr-section-small) 0;
  }

  .rr-final h2 {
    font-size: var(--rr-t-final-small);
  }

  .rr-hero {
    padding-top: var(--rr-s6);
    row-gap: var(--rr-s7);
  }

  .rr-hero-h1 {
    line-height: 0.98;
  }

  .rr-big {
    font-size: var(--rr-t-big-small);
  }

  .rr-band .rr-numbers {
    padding: var(--rr-s4);
  }

  .rr-frac-n {
    font-size: 24px;
  }

  .rr-stat {
    padding: var(--rr-s4) var(--rr-s3);
  }

  .rr-stat:first-child {
    padding-left: var(--rr-s3);
  }

  .rr-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rr-stat:nth-child(odd) {
    padding-left: 0;
    border-left: 0;
  }

  .rr-rabbit {
    grid-template-columns: 1fr;
  }

  .rr-tiles {
    flex-direction: column;
  }

  .rr-tile {
    width: 100%;
  }

  .rr-protocol-cell, .rr-card {
    padding: var(--rr-s5);
  }

  .rr-hero-links a, .rr-cta a {
    width: 100%;
  }

  .rr-hero-links, .rr-cta {
    flex-direction: column;
  }
}

@media (max-width: 359px) {
  .rr-kpis, .rr-meta-strip {
    grid-template-columns: 1fr;
  }
}

@media (hover: none) and (pointer: coarse) {
  .rr-btn kbd {
    display: none;
  }
}

.rr-cine {
  position: relative;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  min-height: max(640px, calc(100vh - var(--rr-header)));
  padding: var(--rr-s8) 0 var(--rr-s6);
  isolation: isolate;
}

.rr-cine .rr-head {
  position: relative;
  z-index: 1;
  max-width: 44%;
  margin: auto 0;
}

.rr-cine .rr-head .rr-eyebrow {
  display: flex;
  align-items: center;
  gap: var(--rr-s3);
  margin: 0 0 var(--rr-s5);
  padding: 0;
  border: 0;
  border-radius: 0;
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-ui);
  font-weight: 400;
  letter-spacing: 0.02em;
  text-transform: none;
}

.rr-rule {
  flex: 1 1 auto;
  min-width: var(--rr-s6);
  max-width: 160px;
  height: 0;
  border-top: 1px solid var(--rr-rule-strong);
}

.rr-vis {
  position: absolute;
  top: 0;
  right: calc(50% - 50vw);
  bottom: 0;
  z-index: 0;
  width: calc(50vw + 6%);
  overflow: hidden;
  pointer-events: none;
  user-select: none;
  -webkit-mask-image: linear-gradient(to right, transparent 0, var(--rr-ink) 45%), linear-gradient(to bottom, var(--rr-ink) 50%, transparent 92%);
  -webkit-mask-composite: source-in;
  mask-image: linear-gradient(to right, transparent 0, var(--rr-ink) 45%), linear-gradient(to bottom, var(--rr-ink) 50%, transparent 92%);
  mask-composite: intersect;
  animation: rr-vis-in var(--rr-fade) ease-out both;
}

@keyframes rr-vis-in {
  from {
    opacity: 0;
  }

  to {
    opacity: 1;
  }
}

.rr-vis-code {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 0 0 0 64px;
  color: var(--rr-faint);
  font-family: var(--rr-mono);
  font-size: clamp(18px, 1.6vw, 22px);
  line-height: 2.4;
}

.rr-vis .rr-cl {
  grid-template-columns: 3ch 2ch auto;
  gap: 0 var(--rr-s5);
  width: max-content;
  min-width: 0;
  padding: 0;
  background: none;
  box-shadow: none;
}

.rr-vis .rr-ln, .rr-vis .rr-tag, .rr-vis .rr-tx {
  color: var(--rr-faint);
}

.rr-vis .rr-cl-add .rr-tag, .rr-vis .rr-cl-add .rr-tx, .rr-vis .rr-cl-del .rr-tag, .rr-vis .rr-cl-del .rr-tx {
  color: var(--rr-bad);
  text-shadow: 0 0 8px color-mix(in srgb, var(--rr-bad) 70%, transparent), 0 0 24px color-mix(in srgb, var(--rr-bad) 40%, transparent);
}

.rr-vis .rr-cl-del, .rr-vis .rr-cl-add {
  background: linear-gradient(to right, color-mix(in srgb, var(--rr-bad) 14%, transparent), transparent 80%);
  box-shadow: inset 3px 0 0 var(--rr-bad);
}

.rr-vis .rr-cl:not(.rr-cl-del):not(.rr-cl-add) {
  opacity: 0.45;
}

.rr-strip {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--rr-s5);
  margin: var(--rr-s7) 0 0;
  padding: var(--rr-s5) 0 0;
  border-top: 1px solid var(--rr-rule);
  list-style: none;
}

.rr-strip li {
  min-width: 0;
}

.rr-strip-n {
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-ui);
}

.rr-strip b {
  color: var(--rr-ink);
  font-size: var(--rr-t-h3);
}

.rr-strip-t {
  display: block;
  margin-top: var(--rr-s1);
  color: var(--rr-muted);
  font-size: var(--rr-t-ui);
}

.rr-stage {
  grid-template-areas: "bars game";
  padding-top: var(--rr-section);
}

@media (max-width: 860px) {
  .rr-cine {
    min-height: 0;
    padding: var(--rr-s6) 0 var(--rr-s5);
  }

  .rr-cine .rr-head {
    max-width: none;
    margin: 0;
  }

  .rr-vis {
    display: none;
  }

  .rr-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .rr-stage {
    grid-template-areas: "game" "bars";
    padding-top: var(--rr-section-small);
  }
}

@media (max-width: 520px) {
  .rr-strip {
    grid-template-columns: 1fr;
  }
}

.rr-steps {
  max-width: 72ch;
  margin: 0 0 var(--rr-s4);
  padding-left: var(--rr-s5);
}

.rr-steps li {
  margin: 0 0 var(--rr-s2);
}

.rr-cmds {
  max-width: 100%;
  margin: 0 0 var(--rr-s4);
  padding: 0;
  list-style: none;
}

.rr-cmds .rr-cmd-pre {
  width: auto;
  max-width: 100%;
  margin: 0 0 var(--rr-s4);
}

.rr-pick {
  width: 100%;
  max-width: 100%;
}

.rr-pt {
  margin: 0 0 var(--rr-s4);
}

.rr-ed {
  margin: 0 0 var(--rr-s3);
  border: 1px solid var(--rr-code-rule);
  background: var(--rr-code-bg);
  color: var(--rr-code-text);
}

.rr-size {
  color: var(--rr-code-gutter);
}

.rr-size.rr-over {
  color: var(--rr-code-text);
  font-weight: 700;
  text-decoration: underline;
}

.rr-ed-body {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  height: 22rem;
}

.rr-gutter {
  min-width: 4ch;
  margin: 0;
  padding: var(--rr-s3) var(--rr-s2) calc(var(--rr-s3) + 24px) var(--rr-s3);
  overflow: hidden;
  border-right: 1px solid var(--rr-code-rule);
  background: var(--rr-code-surface);
  color: var(--rr-code-gutter);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-code);
  line-height: 1.55;
  text-align: right;
  user-select: none;
}

.rr-edit {
  display: block;
  width: 100%;
  min-width: 0;
  height: 100%;
  margin: 0;
  padding: var(--rr-s3);
  overflow: auto;
  border: 0;
  border-radius: 0;
  resize: none;
  background: var(--rr-code-bg);
  color: var(--rr-code-text);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-code);
  line-height: 1.55;
  tab-size: 4;
  white-space: pre;
}

.rr-edit:focus-visible {
  outline: 3px solid var(--rr-focus);
  outline-offset: -3px;
}

.rr-ed-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--rr-s3);
  max-width: none;
  margin: 0 0 var(--rr-s5);
}

.rr-ed-actions .rr-btn-sm {
  margin-left: 0;
}

.rr-state {
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-ui);
}

.rr-diffprev {
  display: block;
  max-height: 20rem;
  margin: 0 0 var(--rr-s4);
  padding: var(--rr-s3) 0;
  overflow: auto;
  border: 1px solid var(--rr-code-rule);
  background: var(--rr-code-bg);
  color: var(--rr-code-text);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-code);
  line-height: 1.55;
}

.rr-dg {
  display: grid;
  grid-template-columns: 2ch auto;
  gap: 0 var(--rr-s2);
  width: max-content;
  min-width: 100%;
  padding: 0 var(--rr-s4) 0 var(--rr-s3);
  white-space: pre;
}

.rr-dg-flat {
  display: block;
}

.rr-dg-tag {
  color: var(--rr-code-gutter);
  user-select: none;
}

.rr-dg-add {
  background: var(--rr-code-add-bg);
  box-shadow: inset 3px 0 0 var(--rr-code-add-bar);
}

.rr-dg-add .rr-dg-tag {
  color: var(--rr-code-add-bar);
}

.rr-dg-del {
  background: var(--rr-code-del-bg);
  box-shadow: inset 3px 0 0 var(--rr-code-del-bar);
  color: var(--rr-code-del-text);
}

.rr-dg-del .rr-dg-tag {
  color: var(--rr-code-del-bar);
}

.rr-dg-note {
  display: block;
  padding: 0 var(--rr-s3);
  color: var(--rr-code-gutter);
}

.rr-dr-result {
  margin: 0 0 var(--rr-s5);
  padding: var(--rr-s5);
  border: 1px solid var(--rr-rule-strong);
  background: var(--rr-paper);
}

.rr-dr-result:focus-visible {
  outline: 3px solid var(--rr-focus);
  outline-offset: 2px;
}

.rr-live-label {
  display: inline-block;
  max-width: none;
  margin: 0 0 var(--rr-s3);
  padding: 4px 10px;
  border: 1px dashed var(--rr-rule-strong);
  background: var(--rr-surface);
  color: var(--rr-ink);
  font-family: var(--rr-mono);
  font-size: var(--rr-t-stamp);
  font-weight: 700;
  letter-spacing: 0.07em;
  text-transform: uppercase;
}

.rr-gate-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--rr-s4);
  margin: 0 0 var(--rr-s4);
}

.rr-gate-card {
  min-width: 0;
  padding: var(--rr-s4);
  border: 1px solid var(--rr-rule);
  background: var(--rr-surface);
}

.rr-gate-name {
  margin: 0 0 var(--rr-s2);
  font-size: var(--rr-t-body);
}

.rr-gate-sub {
  margin: var(--rr-s3) 0 var(--rr-s1);
  color: var(--rr-ink-secondary);
  font-size: var(--rr-t-ui);
}

.rr-gate-top {
  max-width: none;
  margin: 0 0 var(--rr-s2);
}

.rr-gate-reason {
  max-width: none;
  margin: 0 0 var(--rr-s2);
  font-size: var(--rr-t-ui);
  overflow-wrap: anywhere;
}

.rr-gate-fails {
  margin: 0 0 var(--rr-s2);
  padding-left: 1.2em;
  font-family: var(--rr-mono);
  font-size: var(--rr-t-code-small);
  overflow-wrap: anywhere;
}

.rr-gate-card .rr-pre {
  max-height: 14rem;
  margin: 0 0 var(--rr-s2);
  overflow: auto;
  font-size: var(--rr-t-code-small);
}

.rr-gate-rec {
  max-width: none;
  margin: var(--rr-s3) 0 0;
}

.rr-means {
  display: grid;
  gap: var(--rr-s3);
  max-width: 72ch;
  margin: 0;
  padding: 0;
  list-style: none;
}

.rr-rec-row.rr-sel th, .rr-rec-row.rr-sel td {
  background: var(--rr-surface-hover);
}

.rr-rec-row.rr-sel th {
  box-shadow: inset 3px 0 0 var(--rr-ink);
}

@media (max-width: 860px) {
  .rr-gate-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .rr-ed-body {
    height: 18rem;
  }

  .rr-ed-actions .rr-btn, .rr-ed-actions .rr-btn-sm {
    width: 100%;
  }

  .rr-dr-result {
    padding: var(--rr-s3);
  }
}

/* Site v6 (Requirement 28): the security look. */
.rr-cine::before {
  content: "";
  position: absolute;
  top: 0;
  right: calc(50% - 50vw);
  bottom: 0;
  left: calc(50% - 50vw);
  z-index: -1;
  background-image: linear-gradient(var(--rr-grid) 1px, transparent 1px), linear-gradient(90deg, var(--rr-grid) 1px, transparent 1px);
  background-size: var(--rr-cell) var(--rr-cell);
  pointer-events: none;
  -webkit-mask-image: linear-gradient(to bottom, var(--rr-ink) 70%, transparent);
  mask-image: linear-gradient(to bottom, var(--rr-ink) 70%, transparent);
}

.rr-hero-meta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-s2) var(--rr-s5);
  max-width: none;
  margin: 0 0 var(--rr-s5);
  padding: 0;
  font-family: var(--rr-mono);
  font-size: var(--rr-t-micro);
  letter-spacing: 0.08em;
  line-height: 1.4;
  text-transform: uppercase;
}

.rr-hero-meta > div {
  display: inline-flex;
  gap: var(--rr-s2);
}

.rr-hero-meta dt {
  color: var(--rr-muted);
}

.rr-hero-meta dd {
  margin: 0;
  color: var(--rr-ink);
  font-weight: 600;
}

.rr-bars, .rr-play, .rr-chart, .rr-method, .rr-result, .rr-dr-result, .rr-gate-card, .rr-ledger, .rr-powers,
.rr-refusal, .rr-feedback, .rr-diffprev, .rr-cmd {
  border-radius: var(--rr-r-card);
}

.rr-protocol, .rr-cards, .rr-kpis, .rr-meta-strip, .rr-defs, .rr-code, .rr-drawer, .rr-reveal, .rr-ed {
  border-radius: var(--rr-r-card);
  overflow: hidden;
}

.rr-result {
  border: 1px solid var(--rr-rule-strong);
}

.rr-dg-hunk {
  background: var(--rr-code-surface);
  color: var(--rr-code-gutter);
}

.rr-dg-meta {
  color: var(--rr-code-gutter);
}

@media (prefers-reduced-motion: reduce) {
  .rr-vis {
    animation: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation: none !important;
    transition: none !important;
    scroll-behavior: auto !important;
  }

  .rr-tilt, .rr-btn:active, .rr-probe:active, .rr-btn-sm:active, .rr-start:active,
  .rr-drawer[open] > summary::before, .rr-reveal[open] > summary::before {
    transform: none !important;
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


def width_rules() -> str:
    """The whole-percent segment widths ``.rr-pct-0`` to ``.rr-pct-100`` of the charts."""
    return "\n".join(f".rr-pct-{n} {{\n  width: {n}%;\n}}\n" for n in range(101))


def stylesheet(bars: Sequence[tuple[str, int, int]] = ()) -> str:
    """The whole ``rr.css`` of a v2 site."""
    return css_variables() + "\n" + _RULES.replace(".rr-mark {\n", ".rr-mark {\n  background-image: " + MARK_URL + ";\n", 1) + "\n" + width_rules() + ("\n" + bar_rules(bars) if bars else "")

"""The Stylesheet rules of the report.

Every colour, size and space is a ``var(--rr-...)`` of ``tokens.py``. The accent
tokens appear in rules for the ``rr-cell--escaped`` cell only: the accent marks an
escape and nothing else. Every other verdict differs by form (a solid, dashed or
dotted outline and a full, ringed or missing mark), never by colour. No font file,
import, URL, transition or animation is used.
"""

from __future__ import annotations

from redrabbit.report.tokens import css_variables

_RULES = """\
*, *::before, *::after {
  box-sizing: border-box;
}

body {
  margin: 0;
  color: var(--rr-fg);
  background: var(--rr-bg);
  font-family: var(--rr-font);
  font-size: var(--rr-text-1);
  line-height: 1.55;
  -webkit-text-size-adjust: 100%;
  text-size-adjust: 100%;
}

header, main, footer {
  width: min(calc(100% - var(--rr-space-5)), var(--rr-wide));
  margin: 0 auto;
}

header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--rr-space-2) var(--rr-space-4);
  padding-top: var(--rr-space-3);
  padding-bottom: var(--rr-space-3);
  border-bottom: thin solid var(--rr-border);
}

main {
  padding-bottom: var(--rr-space-5);
}

h1 {
  max-width: var(--rr-measure);
  font-size: var(--rr-text-4);
  line-height: 1.15;
  letter-spacing: var(--rr-tight);
  text-wrap: balance;
  margin: var(--rr-space-5) 0 var(--rr-space-3);
}

h2 {
  font-size: var(--rr-text-2);
  line-height: 1.25;
  margin: var(--rr-space-5) 0 var(--rr-space-3);
}

h3 {
  font-size: var(--rr-text-1);
  margin: var(--rr-space-4) 0 var(--rr-space-2);
}

p, ul, ol, dl, blockquote {
  max-width: var(--rr-measure);
}

dt {
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
}

dd {
  margin: 0 0 var(--rr-space-2);
}

blockquote {
  margin: var(--rr-space-2) 0;
  padding-left: var(--rr-space-3);
  border-left: thin solid var(--rr-border);
  color: var(--rr-muted);
}

a {
  color: var(--rr-link);
  text-underline-offset: var(--rr-underline);
}

a:focus-visible, summary:focus-visible, .rr-pre:focus-visible {
  outline: medium solid var(--rr-link);
  outline-offset: var(--rr-space-1);
}

.rr-skip {
  position: absolute;
  top: var(--rr-space-2);
  left: var(--rr-space-3);
  padding: var(--rr-space-2) var(--rr-space-3);
  background: var(--rr-bg);
  clip-path: inset(50%);
}

.rr-skip:focus {
  clip-path: none;
  z-index: 1;
}

code {
  padding: 0 var(--rr-space-1);
  border-radius: var(--rr-radius-1);
  background: var(--rr-surface);
  color: var(--rr-fg);
  font-family: var(--rr-mono);
  font-size: var(--rr-code);
}

footer {
  padding-top: var(--rr-space-3);
  padding-bottom: var(--rr-space-5);
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
  border-top: thin solid var(--rr-border);
}

.rr-site {
  display: inline-flex;
  align-items: center;
  gap: var(--rr-space-2);
  margin: 0;
  font-size: var(--rr-text-0);
  font-weight: 800;
  letter-spacing: var(--rr-track);
  text-transform: uppercase;
}

.rr-site::before {
  content: "";
  width: var(--rr-mark);
  height: var(--rr-mark);
  border: thick solid var(--rr-fg);
}

.rr-nav {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-space-1) var(--rr-space-4);
  margin: 0;
  padding: 0;
  font-size: var(--rr-text-0);
}

.rr-nav a {
  color: var(--rr-muted);
  text-decoration: none;
}

.rr-nav a:hover {
  color: var(--rr-fg);
  text-decoration: underline;
}

.rr-nav a[aria-current="page"] {
  color: var(--rr-fg);
  font-weight: 700;
  text-decoration: underline;
  text-decoration-thickness: var(--rr-underline);
}

.rr-lede {
  margin: 0 0 var(--rr-space-4);
  color: var(--rr-muted);
  font-size: var(--rr-text-2);
  line-height: 1.45;
}

.rr-meta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-space-3) var(--rr-space-5);
  max-width: none;
  margin: 0;
}

.rr-meta dt {
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
}

.rr-meta dd {
  margin: 0;
}

.rr-hash {
  padding: 0;
  background: var(--rr-bg);
  color: var(--rr-fg);
  font-family: var(--rr-mono);
  font-size: var(--rr-text-0);
  overflow-wrap: anywhere;
}

.rr-gates {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(var(--rr-gate-min), 100%), 1fr));
  gap: var(--rr-space-3);
  max-width: none;
  margin: 0;
  padding: 0;
  list-style: none;
}

.rr-gate {
  position: relative;
  border: thin solid var(--rr-border);
  border-radius: var(--rr-radius-2);
}

.rr-gates--map {
  grid-auto-flow: column;
  grid-auto-columns: minmax(0, 1fr);
  grid-template-columns: none;
  gap: 0;
  margin-left: calc(var(--rr-col-id) + var(--rr-col-text));
}

.rr-gates--map .rr-rating {
  font-size: var(--rr-text-2);
}

.rr-gate-body {
  display: flex;
  flex-direction: column;
  gap: var(--rr-space-1);
  height: 100%;
  padding: var(--rr-space-3);
  color: var(--rr-fg);
  text-decoration: none;
}

.rr-gate-body[href] .rr-rating {
  text-decoration: underline;
  text-decoration-thickness: var(--rr-underline);
}

.rr-gate--asleep {
  border: medium solid var(--rr-fg);
}

.rr-gate--blind {
  border: thick solid var(--rr-fg);
}

.rr-gate--blind .rr-rating::before {
  content: "!";
  margin-right: var(--rr-space-2);
}

.rr-gate--unrated {
  border: thin dotted var(--rr-border);
}

.rr-gate-name {
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-text-0);
  overflow-wrap: anywhere;
}

.rr-rating {
  font-size: var(--rr-text-3);
  font-weight: 800;
  line-height: 1.15;
  letter-spacing: var(--rr-tight);
  overflow-wrap: anywhere;
}

.rr-gate--unrated .rr-rating {
  color: var(--rr-muted);
}

.rr-tallies {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-space-1) var(--rr-space-3);
  margin-top: var(--rr-space-1);
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
  overflow-wrap: anywhere;
}

.rr-tallies strong {
  color: var(--rr-fg);
  font-weight: 800;
}

.rr-num {
  color: var(--rr-fg);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.rr-tallies strong .rr-num {
  font-weight: 800;
}

.rr-card .rr-gates {
  margin: var(--rr-space-1) 0 0;
}

.rr-card .rr-rating {
  font-size: var(--rr-text-2);
}

.rr-sr, .rr-label {
  position: absolute;
  width: 0;
  height: 0;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.rr-legend {
  margin: var(--rr-space-3) 0;
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
}

.rr-legend dl {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: var(--rr-space-2) var(--rr-space-4);
  margin: 0;
}

.rr-legend dt {
  color: var(--rr-fg);
  font-weight: 700;
}

.rr-legend dd {
  margin: 0;
}

.rr-table {
  width: 100%;
  border-collapse: collapse;
  font-variant-numeric: tabular-nums;
}

.rr-table th, .rr-cell {
  padding: var(--rr-space-3);
  border-bottom: thin solid var(--rr-border);
  text-align: left;
  vertical-align: top;
  overflow-wrap: anywhere;
}

.rr-table thead th {
  padding-top: var(--rr-space-2);
  padding-bottom: var(--rr-space-2);
  border-bottom: medium solid var(--rr-fg);
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
  font-weight: 600;
}

.rr-table tbody th {
  font-family: var(--rr-mono);
  font-size: var(--rr-text-0);
  font-weight: 600;
}

.rr-map .rr-table {
  display: grid;
}

.rr-map thead, .rr-map tbody {
  display: contents;
}

.rr-map tr {
  display: grid;
  grid-column: 1 / -1;
  grid-template-columns: subgrid;
}

.rr-map th, .rr-map td {
  grid-row: 1;
  min-width: 0;
}

.rr-map td:has(> details.rr-verdict), .rr-map details.rr-verdict {
  display: contents;
}

.rr-map .rr-verdict::details-content {
  display: contents;
}

.rr-verdict:not([open]) > .rr-drawer {
  display: none;
}

.rr-drawer {
  grid-column: 1 / -1;
  min-width: 0;
  padding: var(--rr-space-3);
  border-bottom: thin solid var(--rr-border);
  background: var(--rr-bg);
  color: var(--rr-fg);
}

.rr-cell > p {
  margin: 0 0 var(--rr-space-2);
}

.rr-cell {
  color: var(--rr-fg);
}

.rr-cell--neutral {
  background: var(--rr-bg);
  color: var(--rr-fg);
}

.rr-cell--escaped {
  background: var(--rr-accent-bg);
  color: var(--rr-accent-fg);
}

.rr-pill, p.rr-verdict {
  display: inline-flex;
  align-items: center;
  gap: var(--rr-space-2);
  margin: 0;
  padding: var(--rr-space-1) var(--rr-space-3);
  border: thin solid var(--rr-border);
  border-radius: var(--rr-radius-pill);
  color: var(--rr-fg);
  font-size: var(--rr-text-0);
  font-weight: 600;
  line-height: 1.3;
}

.rr-verdict > summary {
  grid-row: 1;
  min-width: 0;
  padding: var(--rr-space-3) min(var(--rr-space-3), 10%);
  border-bottom: thin solid var(--rr-border);
  background: var(--rr-bg);
  cursor: pointer;
  list-style: none;
}

.rr-pill {
  max-width: 100%;
  flex-wrap: wrap;
  overflow-wrap: anywhere;
}

.rr-verdict > summary::-webkit-details-marker {
  display: none;
}

.rr-pill::before, p.rr-verdict::before {
  content: "";
  flex: none;
  width: 0;
  height: 0;
  border: thick solid var(--rr-fg);
  border-radius: 50%;
}

.rr-pill::after {
  content: "\u25b8 evidence";
  font-weight: 400;
}

.rr-verdict[open] > summary > .rr-pill::after {
  content: "\u25be evidence";
}

.rr-verdict--caught > summary > .rr-pill, p.rr-verdict--caught {
  border: thin solid var(--rr-fg);
  font-weight: 700;
}

.rr-verdict--blocked > summary > .rr-pill, p.rr-verdict--blocked {
  border: thin dashed var(--rr-fg);
}

.rr-verdict--blocked > summary > .rr-pill::before, p.rr-verdict--blocked::before {
  width: var(--rr-mark);
  height: var(--rr-mark);
  border: thin solid var(--rr-fg);
}

.rr-verdict--idle > summary > .rr-pill, p.rr-verdict--idle {
  border: thin dotted var(--rr-border);
  color: var(--rr-muted);
}

.rr-verdict--idle > summary > .rr-pill::before, p.rr-verdict--idle::before {
  width: var(--rr-mark);
  height: var(--rr-mark);
  border: thin dotted var(--rr-muted);
}

.rr-verdict--quiet > summary > .rr-pill, p.rr-verdict--quiet {
  padding-left: 0;
  border-style: none;
  color: var(--rr-muted);
  font-weight: 400;
}

.rr-verdict--quiet > summary > .rr-pill::before, p.rr-verdict--quiet::before {
  display: none;
}

.rr-cell--escaped .rr-verdict > summary {
  background: var(--rr-accent-bg);
}

.rr-cell--escaped .rr-pill, .rr-cell--escaped p.rr-verdict {
  border: thin solid var(--rr-accent);
  background: var(--rr-bg);
  color: var(--rr-accent-fg);
  font-weight: 800;
}

.rr-cell--escaped .rr-pill::before, .rr-cell--escaped p.rr-verdict::before {
  border: thick solid var(--rr-accent);
}

.rr-cell--escaped .rr-k, .rr-cell--escaped blockquote {
  color: var(--rr-accent-fg);
}

.rr-cell--escaped blockquote {
  border-left: thin solid var(--rr-accent);
}

.rr-evidence {
  margin: var(--rr-space-3) 0 0;
  padding-top: var(--rr-space-3);
  border-top: thin solid var(--rr-border);
  color: var(--rr-fg);
}

.rr-evidence h3 {
  margin: 0 0 var(--rr-space-2);
  font-family: var(--rr-mono);
  font-size: var(--rr-text-0);
}

.rr-evidence p {
  margin: var(--rr-space-1) 0;
}

.rr-k {
  margin: var(--rr-space-3) 0 var(--rr-space-1);
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
  font-weight: 600;
}

.rr-answer {
  margin: var(--rr-space-2) 0;
  padding: var(--rr-space-2) var(--rr-space-3);
  border: thin solid var(--rr-border);
  border-radius: var(--rr-radius-1);
  font-size: var(--rr-text-0);
}

.rr-answer .rr-k {
  margin-top: var(--rr-space-2);
}

.rr-pre {
  max-width: 100%;
  overflow-x: auto;
  margin: var(--rr-space-2) 0;
  padding: var(--rr-space-2) var(--rr-space-3);
  border-radius: var(--rr-radius-1);
  background: var(--rr-surface);
  color: var(--rr-fg);
  font-family: var(--rr-mono);
  font-size: var(--rr-text-0);
  line-height: var(--rr-code-leading);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  tab-size: 4;
}

.rr-evidence .rr-pre {
  border: thin solid var(--rr-border);
  scrollbar-width: auto;
  scrollbar-color: var(--rr-border) var(--rr-surface);
}

.rr-evidence .rr-pre--scroll {
  max-height: var(--rr-code-height);
  overflow-y: scroll;
}

.rr-evidence > .rr-pre {
  white-space: pre;
  overflow-wrap: normal;
}

@supports selector(::-webkit-scrollbar) {
  .rr-evidence .rr-pre {
    scrollbar-color: auto;
  }

  .rr-evidence .rr-pre::-webkit-scrollbar {
    width: var(--rr-space-2);
    height: var(--rr-space-2);
    background: var(--rr-surface);
  }

  .rr-evidence .rr-pre::-webkit-scrollbar-thumb {
    background: var(--rr-border);
    border-radius: var(--rr-radius-1);
  }
}

.rr-card {
  max-width: none;
  margin: var(--rr-space-4) 0;
  padding: var(--rr-space-4);
  background: var(--rr-bg);
  color: var(--rr-fg);
  border: thin solid var(--rr-border);
  border-radius: var(--rr-radius-2);
}

.rr-card h2 {
  margin-top: 0;
}

.rr-card dl {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: var(--rr-space-2) var(--rr-space-4);
  max-width: none;
  margin: 0;
}

.rr-card dt {
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
}

.rr-card dd {
  margin: 0;
}

.rr-go {
  margin: var(--rr-space-4) 0 0;
}

.rr-go a {
  display: inline-block;
  padding: var(--rr-space-2) var(--rr-space-3);
  border: thin solid var(--rr-link);
  border-radius: var(--rr-radius-1);
  font-weight: 700;
  text-decoration: none;
}

.rr-go a:hover {
  text-decoration: underline;
}

.rr-reveal {
  margin: var(--rr-space-2) 0;
}

.rr-reveal summary {
  cursor: pointer;
  color: var(--rr-link);
}

.rr-finding {
  padding: var(--rr-space-6) 0 var(--rr-space-5);
}

.rr-finding h1 {
  max-width: var(--rr-display-measure);
  margin: 0 0 var(--rr-space-4);
  font-family: var(--rr-display-font);
  font-size: var(--rr-display);
  font-weight: 400;
  line-height: var(--rr-display-leading);
  text-wrap: initial;
}

.rr-hook {
  margin: 0 0 var(--rr-space-3);
  font-size: var(--rr-text-3);
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: var(--rr-tight);
}

.rr-finding .rr-lede {
  max-width: var(--rr-measure);
  font-size: var(--rr-text-1);
}

.rr-primary {
  margin: var(--rr-space-4) 0 var(--rr-space-6);
}

.rr-primary a {
  display: inline-flex;
  align-items: center;
  min-height: var(--rr-touch);
  padding: var(--rr-space-3) var(--rr-space-4);
  border: medium solid var(--rr-fg);
  border-radius: var(--rr-radius-1);
  background: var(--rr-surface);
  color: var(--rr-fg);
  font-size: var(--rr-text-2);
  font-weight: 750;
  text-decoration: none;
}

.rr-primary a:hover {
  text-decoration: underline;
}

.rr-contrast {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--rr-space-5);
}

.rr-contrast p {
  margin: 0 0 var(--rr-space-3);
  color: var(--rr-muted);
}

.rr-contrast strong {
  color: var(--rr-fg);
  font-variant-numeric: tabular-nums;
}

.rr-track {
  border-bottom: thin solid var(--rr-border);
}

.rr-track span {
  display: block;
  border-top: solid var(--rr-fg);
  border-top-width: var(--rr-space-2);
}

.rr-comparison {
  margin-top: var(--rr-space-5);
}

.rr-comparison-table {
  width: 100%;
  max-width: var(--rr-measure);
  table-layout: fixed;
  border-collapse: collapse;
  font-variant-numeric: tabular-nums;
}

.rr-comparison-table caption {
  text-align: left;
  margin-bottom: var(--rr-space-3);
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
}

.rr-comparison-table th, .rr-comparison-table td {
  padding: var(--rr-space-3) var(--rr-space-2);
  border-bottom: thin solid var(--rr-border);
  text-align: left;
  vertical-align: top;
  overflow-wrap: anywhere;
}

.rr-comparison-table tbody th {
  padding-bottom: var(--rr-space-1);
  border-bottom-style: none;
  color: var(--rr-muted);
}

.rr-comparison-table p {
  margin: 0 0 var(--rr-space-2);
}

.rr-provenance {
  margin: var(--rr-space-3) 0 0;
  color: var(--rr-muted);
  font-size: var(--rr-text-0);
}

.rr-about {
  border-top: thin solid var(--rr-border);
  padding-bottom: var(--rr-space-4);
}

section[id^="round-"] {
  margin: var(--rr-space-5) 0 var(--rr-space-7);
  border-top: thin solid var(--rr-border);
}

section[id^="round-"] h2 {
  font-size: var(--rr-text-3);
  margin-top: var(--rr-space-4);
}

.rr-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--rr-space-4);
}

.rr-options > div {
  min-width: 0;
}

.rr-options h3 {
  margin-top: 0;
}

.rr-options .rr-pre {
  min-height: var(--rr-code-height);
  height: calc(100% - var(--rr-space-5));
  border: thin solid var(--rr-border);
  white-space: normal;
}

.rr-source-line {
  display: grid;
  grid-template-columns: var(--rr-code-gutter) minmax(0, 1fr);
  column-gap: var(--rr-space-2);
  min-height: calc(var(--rr-text-0) * var(--rr-code-leading));
}

.rr-source-text {
  min-width: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.rr-ln {
  color: var(--rr-muted);
  user-select: none;
  text-align: right;
}

.rr-question {
  margin: var(--rr-space-4) 0 var(--rr-space-2);
  font-size: var(--rr-text-2);
  font-weight: 700;
}

.rr-reveal > summary {
  min-height: var(--rr-touch);
  padding: var(--rr-space-3);
  border: thin solid var(--rr-border);
  border-radius: var(--rr-radius-1);
  font-weight: 700;
}

.rr-reveal[open] {
  padding-bottom: var(--rr-space-3);
  border-bottom: thin solid var(--rr-border);
}

.rr-reveal ul {
  display: flex;
  flex-wrap: wrap;
  gap: var(--rr-space-3) var(--rr-space-5);
  padding: 0;
  list-style: none;
  font-family: var(--rr-mono);
  font-weight: 700;
}

.rr-reveal li {
  padding: var(--rr-space-2) var(--rr-space-3);
  border: thin solid var(--rr-border);
  border-radius: var(--rr-radius-1);
}

.rr-reveal > p:first-of-type {
  font-size: var(--rr-text-3);
  font-weight: 700;
}

.rr-instructions > summary {
  min-height: var(--rr-touch);
  padding: var(--rr-space-2) 0;
  color: var(--rr-muted);
}

section[id^="round-"] button {
  min-height: var(--rr-touch);
  padding: var(--rr-space-2) var(--rr-space-3);
  border: thin solid var(--rr-border);
  border-radius: var(--rr-radius-1);
  color: var(--rr-fg);
  background: var(--rr-surface);
  font: inherit;
  cursor: pointer;
}

section[id^="round-"] button:disabled {
  color: var(--rr-muted);
  cursor: default;
}

button:focus-visible {
  outline: medium solid var(--rr-link);
  outline-offset: var(--rr-space-1);
}

section[id^="round-"] output {
  padding: var(--rr-space-3);
  font-family: var(--rr-mono);
  font-variant-numeric: tabular-nums;
}

.rr-nav a {
  display: inline-flex;
  align-items: center;
  min-height: var(--rr-touch);
}

::selection {
  color: var(--rr-fg);
  background: var(--rr-surface);
}

summary {
  cursor: pointer;
}

@media (max-width: 40em) {
  .rr-finding {
    padding-top: var(--rr-space-5);
  }

  .rr-contrast, .rr-options {
    grid-template-columns: minmax(0, 1fr);
    gap: var(--rr-space-4);
  }

  .rr-primary {
    margin-bottom: var(--rr-space-5);
  }

  .rr-options .rr-pre {
    height: auto;
    min-height: 0;
  }

  header, main, footer {
    width: calc(100% - var(--rr-space-4));
  }

  h1 {
    margin-top: var(--rr-space-4);
    font-size: var(--rr-text-3);
  }

  .rr-card dl {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }

  .rr-card dd {
    margin-bottom: var(--rr-space-2);
  }

  .rr-gates--map {
    grid-auto-flow: row;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--rr-space-3);
    margin-left: 0;
  }

  .rr-map .rr-table, .rr-map thead, .rr-map tbody, .rr-map tr,
  .rr-map td:has(> details.rr-verdict), .rr-map details.rr-verdict {
    display: block;
  }

  .rr-map td:has(> details.rr-verdict) {
    padding: 0;
    border-bottom-style: none;
  }

  .rr-map td:has(> details.rr-verdict) > .rr-label {
    margin: 0;
    padding: var(--rr-space-3) var(--rr-space-3) 0;
  }

  .rr-map .rr-verdict > summary:focus-visible {
    outline-offset: calc(-1 * var(--rr-space-1));
  }

  .rr-table, .rr-table tbody, .rr-table tr, .rr-table th, .rr-cell {
    display: block;
    width: 100%;
  }

  .rr-table thead {
    position: absolute;
    width: 0;
    height: 0;
    overflow: hidden;
    clip-path: inset(50%);
  }

  .rr-table tr {
    margin: 0 0 var(--rr-space-4);
    border-top: medium solid var(--rr-fg);
  }

  .rr-table tbody th {
    border-bottom-style: none;
    padding-bottom: 0;
  }

  .rr-label {
    position: static;
    display: block;
    width: auto;
    height: auto;
    margin-bottom: var(--rr-space-1);
    overflow: visible;
    clip-path: none;
    white-space: normal;
    color: var(--rr-muted);
    font-size: var(--rr-text-0);
  }

  .rr-cell--escaped .rr-label {
    color: var(--rr-accent-fg);
  }
}
"""


# The family columns of a guard map (``guarddrill.guardmap.COLUMNS``; a guard test pins the number).
GUARD_FAMILIES = 11

# The guard map: a Rule column, a narrow layer column, then one column per case family. On a wide
# viewport the pill of a family is a tile as wide as its column that wraps between words and keeps
# only its arrow. The map is never narrower than the shared column: a narrower window scrolls it
# sideways, and an opened cell shows its cases as a full-width row held in the visible part.
# Stacked on a phone, the pill is the one of the map Page.
_GUARD_RULES = f"""
.rr-map--guard .rr-table {{
  grid-template-columns: var(--rr-col-id) calc(2 * var(--rr-col-id)) repeat({GUARD_FAMILIES}, minmax(0, 1fr));
}}

.rr-what {{
  color: var(--rr-muted);
  font-family: var(--rr-mono);
  font-size: var(--rr-text-0);
}}

@media (min-width: 40.0625em) {{
  .rr-map--guard {{
    overflow-x: auto;
    container-type: inline-size;
  }}

  .rr-map--guard .rr-table {{
    min-width: var(--rr-wide);
  }}

  .rr-map--guard .rr-drawer {{
    position: sticky;
    left: 0;
    width: 100cqi;
  }}

  .rr-map--guard .rr-verdict > summary {{
    padding: var(--rr-space-3) var(--rr-space-1);
  }}

  .rr-map--guard .rr-pill {{
    display: flex;
    width: 100%;
    padding: var(--rr-space-1);
    border-radius: var(--rr-radius-1);
    overflow-wrap: break-word;
  }}

  .rr-map--guard .rr-pill::after {{
    content: "▸";
  }}

  .rr-map--guard .rr-verdict[open] > summary > .rr-pill::after {{
    content: "▾";
  }}
}}
"""


def stylesheet(gate_counts: tuple[int, ...] = (), guard: bool = False,
               finding_bars: tuple[tuple[int, int], ...] = ()) -> str:
    """The whole ``rr.css``: the token variables, then the rules, then the guard map rules when
    the Site holds a guard page."""
    grids = []
    for count in sorted(set(gate_counts)):
        columns = f" repeat({count}, minmax(0, 1fr))" if count else ""
        grids.append(f".rr-map--gates-{count} .rr-table {{\n"
                     + "  grid-template-columns: var(--rr-col-id) var(--rr-col-text)" + columns + ";\n}\n")
    widest = max((*gate_counts, GUARD_FAMILIES) if guard else gate_counts, default=0)
    for column in range(3, widest + 3):
        grids.append(f".rr-map td:nth-child({column}) > .rr-verdict > summary {{\n"
                     + f"  grid-column: {column};\n}}\n")
    for name, (count, total) in zip(("coverage", "promises"), finding_bars):
        grids.append(f".rr-track--{name} span {{\n  width: {100 * count / total:.1f}%;\n}}\n")
    return css_variables() + "\n" + "\n".join(grids) + _RULES + (_GUARD_RULES if guard else "")

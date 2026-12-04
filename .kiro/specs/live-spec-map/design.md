# Design: Map your own spec (live)

## Modules

- `skeleton/redrabbit/mapview.py`: add `criteria_view(ParseResult) -> CriteriaView` and
  `criteria_payload(view) -> dict`. Pure. Rows keep the `criterion_id`/`text` semantics of `RowView` and add
  `ordinal`, `source_line`, `end_line`. No gate columns, ratings, or record.
- `apps/livedrill/livedrill/specmap.py`:
  - `validate_body(raw) -> str` raises `SpecMapError(status, code)`.
  - `map_text(text) -> dict` runs the worker subprocess (`python -I -S -c WORKER <skeleton dir>`), payload on
    stdin as one ASCII JSON line, result on stdout as one ASCII JSON line. The worker sets RLIMITs (POSIX)
    before reading the text, calls `parse_requirements`, `mapview.criteria_view`, checks the budgets.
  - `handle(raw_body) -> Reply(status, body)` is the function the integration pass registers for
    `POST /api/spec/map`. Fixed error bodies; nothing from the submission is echoed.
- `skeleton/redrabbit/report/linepage.py`: `SPEC_MAP_NAME`, `SPEC_MAP_SCRIPT`, `build_spec_map()`, and a
  keyword `spec_map=False` on `build` that adds the link.

## Decisions

- The response carries no criterion text; the browser slices the text it captured at send time.
- Windows has no `resource` module: there the wall-time kill is the only enforced limit. Linux enforces all.
- The Line link is opt-in so that existing generated output stays byte-identical until integration.
- The page uses existing classes only. Side-by-side layout CSS is left to the integration pass.

## Tests (`apps/livedrill/tests/specmap/`)

- `test_unit.py`: validation, layouts, warnings, empty, projection, error statuses, timeout and recovery.
- `test_property.py`: Hypothesis against the real parser, `Promise.text` reconstructed from source ranges.
- `test_records.py`: committed blob parity for cachetools and Sample B.
- `test_page.py`: page builder, script rules, Line link.

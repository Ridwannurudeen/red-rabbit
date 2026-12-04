# Notice: cachetools

The cachetools drill runs the unmodified test suite of the open-source library cachetools against
small, rule-built edits of its source.

- Upstream: https://github.com/tkem/cachetools (commit `eba200635273fe45b67e669b84cb45f995b27c24`, release v7.2.3).
- Licence: MIT, Copyright (c) 2014-2026 Thomas Kemmer. The full text is in `LICENSE.txt` next to this
  file; it is a byte-for-byte copy of the `LICENSE` file of that commit and it applies to every
  cachetools line that the drill shows or runs.
- This repository holds no upstream file. `manifest.json` binds the files of the upstream tree by git
  blob id and SHA-256; the Context_Dir is built from a local clone. `page-data.json` does hold excerpts
  of the upstream source: the lines of the four pinned functions and the diffs of the edits that the
  page shows. Those excerpts are cachetools code, copied under the licence above.
- Red Rabbit is not affiliated with the cachetools project.
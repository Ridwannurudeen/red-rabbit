# cachetools-context

The committed half of the cachetools drill's offline context. The other half, the upstream files,
is read from a local git clone of cachetools with `git ls-tree` and `git cat-file` (no network) and
checked against `manifest.json` by `python -m livedrill.ctcontext`.

| File | What it is |
|---|---|
| `manifest.json` | the upstream pin (commit `eba20063...`, tree `bf6261f6...`), the git blob id, size and SHA-256 of every upstream file, the overlay (spec and `pytest.ini`, bytes bound), the SHA-256 of the four recorded diffs and of `rabbits.json`, the failing test ids of each recorded rabbit, the roster (360 tests, fingerprint `f33c0a47...`) and the four pinned functions |
| `LICENSE.txt` | the MIT licence of cachetools, a byte-for-byte copy of `LICENSE` at the pin |
| `NOTICE.md` | the attribution |
| `Dockerfile` | the worker image recipe (`rr-ctdrill:1`) |
| `requirements-ct-image.txt` | the pinned pytest of the image |
| `page-data.json` | what the page builder (`skeleton/redrabbit/report/ctdrillpage.py`) reads: the pinned functions, the legal proposals and the diff of each default, the recorded rabbits |

The overlay is the setup commit of `apps/line/exhibit-cachetools/README.md` ("Running the drill"):
the spec at `.kiro/specs/cachetools-docs/requirements.md` and a `pytest.ini` of exactly
`[pytest]\npythonpath = src\n`. The setup commit itself (`b1805df5`) is in no repository we hold, so
the overlay is rebuilt from the README and its bytes are bound here instead of a commit id.

## Commands

```sh
PYTHONPATH=skeleton:apps/livedrill python -m livedrill.ctcontext --clone <clone> --out build/ctctx
PYTHONPATH=skeleton:apps/livedrill python -m livedrill.ctdrill --context build/ctctx --page-data apps/livedrill/cachetools-context/page-data.json
```

`--freeze` rewrites `manifest.json` from a clone; only a maintainer moving the pin needs it.
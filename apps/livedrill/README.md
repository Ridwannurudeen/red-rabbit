# livedrill

The live drill: a visitor picks one of the six promises of the self-drill exhibit, edits the real
parser function that the promise covers, and sees whether each live test gate CAUGHT the change or
let it ESCAPE. The page is `drill.html` of the hosted report; this folder is the service behind it.
A live result is labelled "Live run, not a committed record" and is never stored.

Python 3.12, standard library only. The skeleton never imports from here; this application imports
`redrabbit.livespan` from the skeleton.

| Part | What it is |
|---|---|
| `livedrill/config.py` | every limit, name and fixed message |
| `livedrill/context.py` | `python -m livedrill.context`: the Context_Dir, the pinned tree read from git and checked against `pin.json` |
| `livedrill/pin.py` | reads the Context_Dir: the pinned `parser.py` and the promise table derived from the recorded diffs |
| `livedrill/validator.py` | the body, the promise, the one function, its name and signature; builds the new `parser.py` by replacing the function's span |
| `livedrill/runner.py` | the `docker run` argument list (constants and one random name) and the process handling |
| `livedrill/scrub.py` | shapes and cleans the container's one result line |
| `livedrill/service.py` | the HTTP service on `127.0.0.1:8788`: `POST /api/drill`, `GET /api/health`, queue of 2 + 8 |
| `livedrill/entry.py` | runs inside the container: builds the two trees, applies Landlock and seccomp where the kernel allows, runs both gates |
| `Dockerfile`, `requirements-image.txt` | the image `rr-livedrill:1`, built from the Context_Dir |
| `deploy/` | the systemd unit, the nginx snippets and the commands for the driver |
| `livedrill/ct*.py`, `cachetools-context/` | the cachetools drill: a trusted mutation drill of the open-source library cachetools (see below) |
| `tests/` | one file for each part |

## The two live gates

"Tests before" is the suite at the pin (28 tests); "Tests after" is the suite with Kiro's hardened
`test_parser.py` (42 tests). Both run as the records ran them: `python -P _gate_boot.py
--rootdir=<tree> --confcutdir=<tree> --hypothesis-seed=0 --junitxml=<file> <tree>`, the `full` arm.
For each of the six recorded rabbits the live verdicts, the failing test ids and the counts equal the
committed records (`tests/test_livedrill_entry.py`, on Linux). The AI-reviewer gate is not run live:
every run would spend one-time Kiro credits. Its recorded result is shown for the built-in rabbits
only, on the page, labelled as recorded.

## The cachetools drill

`POST /api/drill/cachetools` takes `{promise, line, rule, arg?, index?}` or `{promise, recorded: true}`:
a line of one of four pinned cachetools functions and a rule of Red Rabbit's mutation grammar
(`skeleton/redrabbit/planter/mutations.py`), never code. The server builds the edit
(`ctmutate.py`), runs the unmodified upstream suite (360 tests) on the clean pin and on the edit in
both arms, each in a fresh container of `rr-ctdrill:1` (`ctrunner.py`, `ctworker.py`), and answers
the parser drill's fields plus both phases, a rating per arm and the built diff (`ctdrill.py`). The
two drills share one `runner.SlotAllocator`, so they never run more than two containers. The
context is read from a local clone with git only (`ctcontext.py`, `cachetools-context/README.md`);
the page is `cachetools-drill.html` (`skeleton/redrabbit/report/ctdrillpage.py`). The spec is
`.kiro/specs/live-cachetools-drill/`. Route registration is the integration's.

## Run it locally

```sh
python -m livedrill.context --repo . --out build/ctx
docker build -f apps/livedrill/Dockerfile -t rr-livedrill:1 build/ctx
PYTHONPATH=skeleton:apps/livedrill python -m livedrill --context build/ctx
```

## Security in one table

The threat model is in `.kiro/specs/live-drill/design.md`. In short: the visitor's function runs
only in a fresh container (`--network none --read-only --tmpfs /tmp:rw,size=64m,noexec
--memory 512m --pids-limit 128 --user 65534:65534 --cap-drop ALL --security-opt
no-new-privileges`, default seccomp, no mount), the server builds the whole file, the source goes to
the container on standard input only, never into an argument, and the service keeps nothing.
The `docker` group is root-equivalent, so the service stays small and strict.

## Tests

```sh
PYTHONPATH=skeleton:apps/guarddrill:apps/line python -m pytest -q apps/livedrill/tests/test_livedrill_validator.py
```

One process for each file. `ctx_dir` builds the Context_Dir from the repository's history; on a copy
without `.git`, set `RR_LIVEDRILL_CONTEXT` to a Context_Dir built elsewhere. The entry tests need
Linux; no test needs Docker, and none starts a container.

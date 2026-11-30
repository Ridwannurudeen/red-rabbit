"""``python -m redrabbit.report``: the command that builds the static site from stored records.

The check order is fixed (Requirement 1.10). The first failure ends the run, and a refusal
(exit code 2) writes nothing:

1. the arguments: ``--guard``, ``--guard-label``, at least one record, ``--spot`` with its
   partners, and the inputs that are not built yet;
2. ``--title``, ``--base-url``, ``--repo-url``;
3. each Source_Record in the order ``--drill`` (with its Privacy_Sidecar, when there is one),
   ``--harden``, then the provider loader;
4. (the links between records, the ``--spot`` inputs: later tasks);
5. the Out_Folder, then the build in memory, then the preflight of the files to write;
6. the Output_Scan (exit code 1 on a violation) and, with ``--check``, the compare;
7. the write.

``--check`` writes nothing. Its preflight refuses only what makes reading unsafe or the folder
unknown: an Out_Folder that a run may not use, a malformed previous manifest, and a link or a
reparse point at the Out_Folder or at a file name. A foreign file, a folder or a missing file at
a Site name (the manifest included) is a difference, and the command exits with code 1.

Standard output lists the files written, one per line, then ``Pages: <n>``. Standard error holds
every message. When a write fails, standard output lists the files that the run replaced and left,
and standard error names the new files that it took back and those that it could not. The command
starts no process, makes no request and reads no environment variable.
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from pathlib import Path
from typing import Callable, Sequence

from redrabbit.inputs import InputError
from redrabbit.mapview import build_map_view
from redrabbit.records import drill_record_from_dict
from redrabbit.report import build, outdir, privacyfile, scan
from redrabbit.report.allow import EMPTY, Privacy
from redrabbit.report.index import DEFAULT_TITLE
from redrabbit.report.plan import DrillSource, Provider, SitePlan
from redrabbit.report.shell import check_base_url, readme_url
from redrabbit.report.sources import OUTSIDE, read_source

EXIT_OK, EXIT_FAILURE, EXIT_USAGE = 0, 1, 2

TITLE_MAX = 120
GUARD_COMMAND = "python -m guarddrill.report"

ProviderLoader = Callable[[], Sequence[Provider]]


class _Parser(argparse.ArgumentParser):
    """An argument parser that raises instead of exiting, so ``main`` can return the code."""

    def error(self, message: str):  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def build_parser(guard: bool = False) -> argparse.ArgumentParser:
    """The parser of the command. ``guard=True`` adds ``--guard`` (the Guard_Report_Command).

    Without it, ``--guard`` is still parsed, hidden, so that ``main`` can refuse it with a message
    that names ``python -m guarddrill.report``. ``--guard-label`` is parsed on both commands for
    the same reason: no flag sets a guard label.
    """
    parser = _Parser(
        prog="python -m guarddrill.report" if guard else "python -m redrabbit.report",
        description="Build the static report site from stored Red Rabbit records.",
        allow_abbrev=False,
    )
    parser.add_argument("--out", required=True, metavar="FOLDER", help="the Out_Folder (docs/ inside a working tree)")
    parser.add_argument("--drill", action="append", default=[], metavar="FILE", help="a drill-record.json (repeatable)")
    parser.add_argument("--harden", action="append", default=[], metavar="FILE", help="a harden-record.json (repeatable)")
    if guard:
        parser.add_argument("--guard", action="append", default=[], metavar="FILE", help="a Guard_Record (repeatable)")
    else:
        parser.add_argument("--guard", action="append", nargs="?", const="", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--guard-label", nargs="?", const="", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--spot", metavar="FILE", help="the drill record of the spot-the-rabbit page")
    parser.add_argument("--rabbits", metavar="FOLDER", help="the Rabbit_Folder of --spot")
    parser.add_argument("--repo", metavar="FOLDER", help="the git working tree of --spot")
    parser.add_argument("--title", metavar="TEXT", help=f"the title of the index page (default: {DEFAULT_TITLE})")
    parser.add_argument("--base-url", metavar="PATH", help="a path prefix for every link, such as /red-rabbit/")
    parser.add_argument("--repo-url", metavar="URL", help="https://github.com/<owner>/<repository>")
    parser.add_argument("--check", action="store_true", help="compare the folder with a fresh build; write nothing")
    return parser


def _say(message: str) -> None:
    print(message, file=sys.stderr)


def _refuse(message: str) -> int:
    _say(f"error: {message}")
    return EXIT_USAGE


def _check_title(title: str) -> str | None:
    if title.strip() == "":
        return "--title is empty"
    if len(title) > TITLE_MAX:
        return f"--title is longer than {TITLE_MAX} characters"
    if any(unicodedata.category(ch) == "Cc" for ch in title):
        return "--title holds a control character"
    return None


def _load_drill(path: str, n: int) -> tuple[DrillSource, Privacy]:
    source = read_source("drill", Path(path))
    try:
        data = json.loads(source.data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise InputError(f"--drill {source.name}: not valid UTF-8 JSON: {exc}") from exc
    try:
        record = drill_record_from_dict(data)
        view = build_map_view(record)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise InputError(f"--drill {source.name}: {exc}") from exc
    tracked, identifiers = privacyfile.load_sidecar(Path(path), source.sha256, source.run_id)
    # The repo-relative location of a record is made by read_source, never typed: it is tracked.
    locations = [] if source.location == OUTSIDE else [source.location]
    privacy = privacyfile.privacy_of_record(record, [*tracked, *locations], identifiers)
    return DrillSource(source=source, record=record, view=view, n=n), privacy


def _print_written(names: Sequence[str]) -> None:
    for name in names:
        print(name)


def main(argv: Sequence[str] | None = None, providers: ProviderLoader | None = None) -> int:
    """Run the command and return its exit code (0, 1 or 2). ``providers`` is the loader of the Guard command."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE

    # 1. The arguments.
    if args.guard is not None:
        return _refuse(
            "--guard is not an argument of this command; "
            f"build the Guard Drill pages with {GUARD_COMMAND}"
        )
    if args.guard_label is not None:
        return _refuse("--guard-label is not accepted: guard labels are generated as `Guard <n>`")
    if args.out.strip() == "":
        return _refuse("--out is empty")
    if not args.drill and not args.harden and providers is None:
        return _refuse("at least one record is needed: give --drill, --harden or --guard")
    if args.spot is None and (args.rabbits is not None or args.repo is not None):
        return _refuse("--rabbits and --repo need --spot")
    if args.spot is not None:
        missing = [flag for flag, value in (("--rabbits", args.rabbits), ("--repo", args.repo)) if value is None]
        if missing:
            return _refuse(f"--spot needs {' and '.join(missing)}")
    if args.harden:
        return _refuse("--harden: not built yet")
    if args.spot is not None:
        return _refuse("--spot: not built yet")

    # 2. --title, --base-url, --repo-url.
    title = DEFAULT_TITLE
    if args.title is not None:
        problem = _check_title(args.title)
        if problem:
            return _refuse(problem)
        title = args.title
    base_url = ""
    if args.base_url is not None:
        try:
            if args.base_url == "":
                raise ValueError("it is empty")
            base_url = check_base_url(args.base_url)
        except ValueError:
            return _refuse(
                f"--base-url {args.base_url!r} is not a path that starts with /, ends with / "
                "and uses only the characters A-Z a-z 0-9 . _ ~ - /"
            )
    repo_url = args.repo_url
    if repo_url is not None:
        try:
            readme_url(repo_url)
        except ValueError:
            return _refuse(f"--repo-url {repo_url!r} is not https://github.com/<owner>/<repository>")

    # 3. The Source_Records: --drill files, then the provider loader.
    try:
        loaded_drills = [_load_drill(path, n) for n, path in enumerate(args.drill, start=1)]
        drills = tuple(drill for drill, _ in loaded_drills)
        privacy = EMPTY
        for _, found in loaded_drills:
            privacy = privacy.merged(found)
        loaded: tuple[Provider, ...] = tuple(providers()) if providers is not None else ()
    except InputError as exc:
        return _refuse(str(exc))
    if not drills and not loaded:
        return _refuse("at least one record is needed: give --drill, --harden or --guard")

    # 5. The Out_Folder, the build in memory and the preflight of the files to write.
    out = Path(args.out)
    try:
        state = outdir.check_out_folder(out)
    except InputError as exc:
        return _refuse(str(exc))
    plan = SitePlan(title=title, base_url=base_url, repo_url=repo_url, drills=drills, providers=loaded, privacy=privacy)
    try:
        files = build.build_site(plan)
    except (ValueError, UnicodeEncodeError) as exc:
        _say(f"error: the site could not be built: {exc}")
        return EXIT_FAILURE
    try:
        # The prepared state is the one the write uses: it holds what the preflight saw at each target.
        state = outdir.preflight(state, files, check=args.check)
    except InputError as exc:
        return _refuse(str(exc))

    # 6. The Output_Scan, then --check. The scan trusts the Base_Url of this run, not the pages.
    found = scan.violations(files.files, repo_url, base_url=base_url, privacy=privacy)
    if found:
        for violation in found:
            _say(f"error: {violation}")
        return EXIT_FAILURE
    if args.check:
        differences = outdir.compare_site(out, files)
        for line in differences:
            print(line)
        return EXIT_FAILURE if differences else EXIT_OK

    # 7. The write.
    try:
        report = outdir.write_site(out, files, state)
    except InputError as exc:
        return _refuse(str(exc))
    except outdir.WriteError as exc:
        _print_written(exc.written)
        _say(f"error: {exc}")
        for name in exc.rolled_back:
            _say(f"took back {name}, which this run had written")
        for name in exc.left_new:
            _say(f"left {name}, which this run had written: it changed or could not be removed; "
                 "remove it before the next run")
        return EXIT_FAILURE
    except OSError as exc:
        _say(f"error: cannot write the site: {exc.strerror or exc}")
        return EXIT_FAILURE
    _print_written(report)
    for name in report.removed:
        _say(f"removed the stale file {name}")
    print(f"Pages: {sum(1 for name in files.files if name.endswith('.html'))}")
    return EXIT_OK

"""``python -m redrabbit.report``: the command that builds the static site from stored records.

The check order is fixed (Requirement 1.10). The first failure ends the run, and a refusal
(exit code 2) writes nothing:

1. the arguments: ``--guard``, ``--guard-label``, at least one record, ``--spot`` with its
   partners, and the inputs that are not built yet;
2. ``--title``, ``--base-url``, ``--repo-url``;
3. each Source_Record in the order ``--drill`` (with its Privacy_Sidecar, when there is one),
   ``--harden``, then the provider loader;
4. the links between the records (a hardener record to the drill whose sha256 is its
   ``record_sha256``) and the ``--spot`` inputs: the record must be one of the ``--drill``
   files, the Rabbit_Folder must agree with it, and the rounds are built from the base commit
   of ``--repo`` through the shared hardened Git helper;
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
import hashlib
import json
import os
import stat
import sys
import unicodedata
from dataclasses import replace
from pathlib import Path
from typing import Callable, Sequence

from redrabbit.inputs import InputError
from redrabbit.live import read_regular
from redrabbit.manifest import MANIFEST_NAME as RABBIT_MANIFEST_NAME
from redrabbit.manifest import parse_manifest
from redrabbit.mapview import build_map_view
from redrabbit.records import CodeRabbit, drill_record_from_dict
from redrabbit.report import build, exhibit, gitblob, livepage, outdir, privacyfile, publicsrc, scan, site2, trail, ui
from redrabbit.report.allow import EMPTY, Privacy
from redrabbit.report.hardenread import HardenError, HoleView, load_harden
from redrabbit.report.controls import MAX_FILE_BYTES, load_controls
from redrabbit.report.index import DEFAULT_TITLE, SELF_AFTER_SHA256, SELF_DRILL_SHA256, SELF_PIN
from redrabbit.report.plan import DrillSource, HardenSource, LiveInput, Provider, SitePlan, SiteV2, SpotInput
from redrabbit.report.redact import redact
from redrabbit.report.rounds import Round2, pick_rounds
from redrabbit.report.shell import check_base_url, readme_url
from redrabbit.report.sources import OUTSIDE, read_source, read_text_file
from redrabbit.report.spot import Round, build_round

EXIT_OK, EXIT_FAILURE, EXIT_USAGE = 0, 1, 2

TITLE_MAX = 120
DIFF_MAX_BYTES = 2_000_000  # the largest proposed test diff that the hardener page reads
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
    parser.add_argument("--after", metavar="FILE", help="the exact after self-drill record for the before/after comparison")
    parser.add_argument("--rabbits", metavar="FOLDER", help="the Rabbit_Folder of --spot")
    parser.add_argument("--repo", metavar="FOLDER", help="the git working tree of --spot")
    parser.add_argument("--spot-ref", metavar="COMMIT", help="the full commit whose files --spot reads (default: the base commit of the --spot record)")
    parser.add_argument("--site-v2", action="store_true", help="write the v2 site: Play, Line, Guard Drill, cachetools and How it's made")
    parser.add_argument("--controls", metavar="FOLDER", help="the folder of clean controls and evidence.json (with --site-v2)")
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
    # The loader admits any finite time; a page shows at most ui.MAX_SECONDS (Requirement 24).
    times = [a.duration_seconds for a in record.answers.values()]
    times += [a.duration_seconds for a in record.baseline_answers.values()]
    if any(t is not None and t > ui.MAX_SECONDS for t in times):
        raise InputError(f"--drill {source.name}: a duration_seconds of more than {ui.MAX_SECONDS} seconds "
                         "is too large to show")
    tracked, identifiers = privacyfile.load_sidecar(Path(path), source.sha256, source.run_id)
    # The repo-relative location of a record is made by read_source, never typed: it is tracked.
    locations = [] if source.location == OUTSIDE else [source.location]
    privacy = privacyfile.privacy_of_record(record, [*tracked, *locations], identifiers)
    return DrillSource(source=source, record=record, view=view, n=n), privacy


def _diff_beside(record_path: Path, hole: HoleView) -> str | None:
    """The proposed test diff that lies beside the Harden_Record, when it is the one the record names.

    The path in the record must be a plain relative path, the file a regular file (not a link)
    inside the record's folder, of at most ``DIFF_MAX_BYTES`` bytes, with the recorded sha256 and
    valid UTF-8. Anything else gives None, and the page says that the diff file does not match.
    """
    if hole.diff_path is None or hole.diff_sha256 is None or not gitblob.plain_relative_path(hole.diff_path):
        return None
    try:
        folder = Path(os.path.abspath(record_path)).parent
        parts = hole.diff_path.split("/")
        target = folder.joinpath(*parts)
        parents: list[tuple[Path, tuple[int, int]]] = []
        for parent in reversed(target.parents[:len(parts)]):
            seen = os.lstat(parent)
            identity = outdir._identity(seen)
            if outdir.is_link(seen) or not stat.S_ISDIR(seen.st_mode) or not all(identity):
                return None
            parents.append((parent, identity))
        before = os.lstat(target)
        outdir._plain(before, "the proposed diff")
        target.resolve().relative_to(folder.resolve())
        if before.st_size > DIFF_MAX_BYTES:
            return None
        with outdir._open_nofollow(target) as handle:
            opened = os.fstat(handle.fileno())
            outdir._plain(opened, "the opened proposed diff")
            marks = {(outdir._identity(st), st.st_size, st.st_mtime_ns) for st in (before, opened)}
            if len(marks) != 1:
                return None
            for parent, identity in parents:
                seen = os.lstat(parent)
                if outdir.is_link(seen) or not stat.S_ISDIR(seen.st_mode) or outdir._identity(seen) != identity:
                    return None
            data = handle.read(DIFF_MAX_BYTES + 1)
            if len(data) > DIFF_MAX_BYTES or len(data) != opened.st_size:
                return None
            closed = os.fstat(handle.fileno())
            outdir._plain(closed, "the read proposed diff")
        for parent, identity in parents:
            seen = os.lstat(parent)
            if outdir.is_link(seen) or not stat.S_ISDIR(seen.st_mode) or outdir._identity(seen) != identity:
                return None
        after = os.lstat(target)
        outdir._plain(after, "the proposed diff")
        marks.update((outdir._identity(st), st.st_size, st.st_mtime_ns) for st in (closed, after))
        if len(marks) != 1:
            return None
        if hashlib.sha256(data).hexdigest() != hole.diff_sha256:
            return None
        return data.decode("utf-8")
    except (OSError, ValueError, outdir._Uncertain):
        return None


def _load_harden(path: str, n: int, drills: Sequence[DrillSource]) -> HardenSource:
    source = read_source("harden", Path(path))
    try:
        view = load_harden(source.data)
    except HardenError as exc:
        raise InputError(f"--harden {source.name}: {exc}") from exc
    drill_n = next((d.n for d in drills if d.source.sha256 == view.record_sha256), None)
    diffs = {hole.promise_id: _diff_beside(Path(path), hole) for hole in view.holes if hole.diff_path is not None}
    return HardenSource(source=source, view=view, n=n, drill_n=drill_n, diff_text_by_promise=diffs)


def _read_text(path: Path, argument: str) -> str:
    return read_text_file(path, MAX_FILE_BYTES, f"{argument} {path.name}")


def _spot_checks(spot: str, rabbits: str, repo: str, drills: Sequence[DrillSource],
                 spot_ref: str | None = None) -> tuple[DrillSource, dict[str, CodeRabbit], gitblob.BlobReader]:
    """The checks of ``--spot``: the record is one of the drills, the Rabbit_Folder agrees with it,
    and the blob reader opens the commit. Returns the drill, its code rabbits and the reader."""
    spot_path = Path(spot)
    try:
        data = read_regular(spot_path, max((len(d.source.data) for d in drills), default=0))
    except ValueError as exc:
        raise InputError(f"--spot {spot_path.name} must be a regular file byte-identical to a --drill record") from exc
    except OSError as exc:
        raise InputError(f"--spot {spot_path.name}: cannot read: {exc.strerror or exc}") from exc
    match = next((d for d in drills if d.source.data == data), None)
    if match is None:
        raise InputError(f"--spot {spot_path.name} is not byte-identical to any --drill record")
    folder, repo_path = Path(rabbits), Path(repo)
    if not folder.is_dir():
        raise InputError(f"--rabbits {folder.name}: not a folder")
    if not repo_path.is_dir():
        raise InputError(f"--repo {repo_path.name}: not a folder")
    manifest = folder / RABBIT_MANIFEST_NAME
    if not manifest.is_file():
        raise InputError(f"--rabbits {folder.name}: has no {RABBIT_MANIFEST_NAME}")
    record = match.record
    by_id: dict[str, CodeRabbit] = {}
    seen_ids: set[str] = set()
    for rabbit in record.rabbits:
        if rabbit.rabbit_id in seen_ids:
            raise InputError(f"--spot: duplicate rabbit id {rabbit.rabbit_id!r}")
        seen_ids.add(rabbit.rabbit_id)
        if isinstance(rabbit, CodeRabbit):
            by_id[rabbit.rabbit_id] = rabbit
    criteria = [c.id for c in record.criteria]
    criteria += sorted({r.promise_id for r in by_id.values()} - set(criteria))
    diff_names = sorted(p.name for p in folder.glob("*.diff") if p.is_file())
    if not diff_names:
        raise InputError(f"--rabbits {folder.name}: holds no *.diff file")
    try:
        entries = parse_manifest(_read_text(manifest, "--rabbits"), diff_names, criteria)
    except RecursionError as exc:
        raise InputError(f"--rabbits {folder.name}: {RABBIT_MANIFEST_NAME}: invalid JSON: {exc}") from exc
    except InputError as exc:
        raise InputError(f"--rabbits {folder.name}: {exc}") from exc
    listed = {entry.diff[: -len(".diff")] for entry in entries}
    missing = sorted(set(by_id) - listed)
    if missing:
        raise InputError(f"--rabbits: no diff for rabbit {missing[0]!r} of the --spot record")
    for entry in entries:
        rabbit_id = entry.diff[: -len(".diff")]
        if rabbit_id not in by_id:
            raise InputError(f"--rabbits: rabbit {rabbit_id!r} is not a rabbit of the --spot record")
        if _read_text(folder / entry.diff, "--rabbits") != by_id[rabbit_id].patch:
            raise InputError(f"--rabbits: the diff of rabbit {rabbit_id!r} differs from the --spot record")

    read_blob = gitblob.BlobReader(repo_path, spot_ref if spot_ref is not None else record.base_commit)
    if spot_ref is not None and read_blob.commit is None:
        raise InputError("--spot-ref: the commit is not in --repo (a full commit id that the repository holds is needed)")
    return match, by_id, read_blob


def _load_spot(spot: str, rabbits: str, repo: str, drills: Sequence[DrillSource], spot_ref: str | None = None) -> SpotInput:
    """The rounds of ``--spot``: the record is one of the drills, the Rabbit_Folder agrees with it."""
    match, by_id, read_blob = _spot_checks(spot, rabbits, repo, drills, spot_ref)

    rounds: list[Round] = []
    reasons: list[str] = []
    for rabbit in by_id.values():
        built = build_round(rabbit.rabbit_id, rabbit.patch, read_blob)
        if isinstance(built, Round):
            rounds.append(built)
        else:
            reasons.append(f"rabbit {rabbit.rabbit_id!r}: {built.reason}")
    if not rounds:
        raise InputError("--spot: no round could be built. " + ("; ".join(reasons) or "the record holds no code rabbit"))
    return SpotInput(drill_n=match.n, rounds=tuple(rounds))


def _load_v2(args: argparse.Namespace, drills: Sequence[DrillSource], privacy: Privacy
             ) -> tuple[tuple[Round2, ...], trail.Trail, LiveInput, Privacy]:
    """The inputs of ``--site-v2`` besides the records: the four rounds, the controls, the trail and
    the live drill input, with the privacy record that adds the pinned file's path and names."""
    shown = exhibit.roles(drills)
    match, _by_id, read_blob = _spot_checks(args.spot, args.rabbits, args.repo, drills, args.spot_ref)
    if match.source.sha256 != shown.before.source.sha256:
        raise InputError("--spot must name the exact self-drill before record")
    if read_blob.commit is None:
        raise InputError("--spot-ref: the commit of the spot files is not in --repo; give --spot-ref a commit that it holds")
    controls = load_controls(Path(args.controls), shown.controls.record)
    rounds = pick_rounds(shown.before, shown.reviewer, shown.controls, controls, read_blob,
                         shows=lambda text: redact(text, privacy) == text)
    found = trail.read(Path(args.repo))
    if found.pin != SELF_PIN:
        raise InputError("--repo: pin.json names another exhibit pin than the one of the records")
    try:
        # A reader of its own: the spot reader's deadline runs from when it was made, before the rounds.
        live = livepage.load_input(shown, gitblob.BlobReader(Path(args.repo), found.pin), found.pin,
                                   _read_text(Path(args.repo) / trail.PIN, "--repo"))
    except livepage.LiveInputError as exc:
        raise InputError(f"--site-v2: the live drill: {exc}") from exc
    extra = livepage.privacy_of(live)
    try:
        shown = [livepage.encode_text(t) for p in live.promises for t in (p.pinned, p.recorded)]
    except livepage.LiveInputError as exc:
        raise InputError(f"--site-v2: the live drill: {exc}") from exc
    for text in shown:
        if redact(text, privacy.merged(extra)) != text:
            raise InputError("--site-v2: the live drill: the Redaction would change the text of a pinned function")
    return rounds, found, live, extra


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
    if args.spot is None and (args.rabbits is not None or args.repo is not None or args.spot_ref is not None):
        return _refuse("--rabbits, --repo and --spot-ref need --spot")
    if args.spot_ref is not None and not gitblob.is_commit_id(args.spot_ref):
        return _refuse("--spot-ref is not a full lower-case commit id")
    if args.after is not None and args.spot is None:
        return _refuse("--after needs --spot with the exact before self-drill record")
    if args.spot is not None:
        missing = [flag for flag, value in (("--rabbits", args.rabbits), ("--repo", args.repo)) if value is None]
        if missing:
            return _refuse(f"--spot needs {' and '.join(missing)}")
    if args.controls is not None and not args.site_v2:
        return _refuse("--controls needs --site-v2")
    if args.site_v2:
        for flag, value in (("--spot", args.spot), ("--controls", args.controls), ("--repo-url", args.repo_url)):
            if value is None:
                return _refuse(f"--site-v2 needs {flag}")
        for flag, value in (("--after", args.after), ("--base-url", args.base_url), ("--title", args.title)):
            if value is not None:
                return _refuse(f"--site-v2 does not take {flag}: the pages link by file name and the site holds its own title")
        if args.harden:
            return _refuse("--site-v2 does not take --harden")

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

    # 3. The Source_Records: --drill files, --harden files, then the provider loader.
    # 4. The links between them and the --spot inputs.
    try:
        loaded_drills = [_load_drill(path, n) for n, path in enumerate(args.drill, start=1)]
        drills = tuple(drill for drill, _ in loaded_drills)
        privacy = EMPTY
        for _, found in loaded_drills:
            privacy = privacy.merged(found)
        drill_paths = list(args.drill)
        after_n = None
        if args.after is not None:
            after, after_privacy = _load_drill(args.after, len(drills) + 1)
            if after.source.sha256 != SELF_AFTER_SHA256:
                raise InputError("--after must match the exact after self-drill record digest")
            before = read_source("drill", Path(args.spot))
            if before.sha256 != SELF_DRILL_SHA256 or not any(d.source.data == before.data for d in drills):
                raise InputError("--after needs --spot to name the exact before self-drill --drill record")
            existing = next((d for d in drills if d.source.sha256 == after.source.sha256), None)
            after_n = existing.n if existing is not None else after.n
            if existing is None:
                drills += (after,)
                drill_paths.append(args.after)
            privacy = privacy.merged(after_privacy)
        hardens = tuple(_load_harden(path, n, drills) for n, path in enumerate(args.harden, start=1))
        loaded: tuple[Provider, ...] = tuple(providers()) if providers is not None else ()
        spot = (_load_spot(args.spot, args.rabbits, args.repo, drills, args.spot_ref)
                if args.spot is not None and not args.site_v2 else None)
        v2_rounds, v2_trail, v2_live = (), None, None
        if args.site_v2:
            v2_rounds, v2_trail, v2_live, live_privacy = _load_v2(args, drills, privacy)
            privacy = privacy.merged(live_privacy)
        for harden in hardens:
            privacy = privacy.merged(privacyfile.privacy_of_harden(harden))
        if spot is not None:
            privacy = privacy.merged(privacyfile.privacy_of_spot(spot))
        if args.repo is not None:
            # Words of text that the repository already publishes (Requirement 15.11); nothing when the pin is absent.
            privacy = privacy.merged(publicsrc.privacy_of(Path(args.repo)))
    except InputError as exc:
        return _refuse(str(exc))
    if not drills and not hardens and not loaded:
        return _refuse("at least one record is needed: give --drill, --harden or --guard")

    # 5. The Out_Folder, the build in memory and the preflight of the files to write.
    out = Path(args.out)
    try:
        state = outdir.check_out_folder(out)
    except InputError as exc:
        return _refuse(str(exc))
    v2_plan = None
    if args.site_v2:
        def where(path: str) -> str:
            if state.root is None:
                return OUTSIDE
            try:
                return Path(path).resolve().relative_to(state.root).as_posix()
            except (OSError, ValueError):
                return OUTSIDE

        flags = {"--spot": args.spot, "--rabbits": args.rabbits, "--repo": args.repo, "--controls": args.controls}
        paths = {flag: where(path) for flag, path in flags.items()}
        drills = tuple(replace(drill, source=replace(drill.source, location=where(path)))
                       for drill, path in zip(drills, drill_paths))
        loaded = tuple(loaded)
        privacy = privacy.with_tracked(
            location for location in (*paths.values(), *(d.source.location for d in drills),
                                      *(i.location for p in loaded for i in p.sources())) if location != OUTSIDE)
        v2_plan = SiteV2(rounds=v2_rounds, trail=v2_trail, paths=paths, live=v2_live,
                         spot_ref=args.spot_ref if args.spot_ref is not None
                         else next(d for d in drills if d.source.sha256 == SELF_DRILL_SHA256).record.base_commit)
    try:
        spot_paths = None
        if spot is not None:
            locations: list[str] = []
            for path in (*drill_paths, *args.harden, args.spot, args.rabbits, args.repo):
                location = OUTSIDE
                if state.root is not None:
                    try:
                        location = Path(path).resolve().relative_to(state.root).as_posix()
                    except (OSError, ValueError):
                        location = OUTSIDE
                locations.append(location)
            drills = tuple(replace(drill, source=replace(drill.source, location=location))
                           for drill, location in zip(drills, locations[:len(drills)]))
            hardens = tuple(replace(harden, source=replace(harden.source, location=location))
                            for harden, location in zip(hardens, locations[len(drills):-3]))
            spot_paths = (locations[-3], locations[-2], locations[-1])
            # The spellings relative to the Out_Folder's work tree root are made here, never typed.
            privacy = privacy.with_tracked(location for location in locations if location != OUTSIDE)
        plan = SitePlan(title=title, base_url=base_url, repo_url=repo_url, drills=drills, hardens=hardens,
                        providers=loaded, spot=spot, privacy=privacy, after_n=after_n, v2=v2_plan)
        if v2_plan is not None:
            files = site2.build_site2(plan)
        else:
            files = build.build_site(plan, spot_paths=spot_paths) if spot is not None else build.build_site(plan)
        # The record the build rendered with: the provider strings, labels and commits, and the
        # digests of the Source_Records. The scan adds the sha256 of each file itself.
        # The scan also refuses the current user's name, whole and by atom (Requirement 15.16).
        scan_privacy = build.site_privacy(plan).merged(Privacy(logins=privacyfile.current_user_names()))
    except (ValueError, UnicodeEncodeError) as exc:
        _say(f"error: the site could not be built: {exc}")
        return EXIT_FAILURE
    try:
        # The prepared state is the one the write uses: it holds what the preflight saw at each target.
        state = outdir.preflight(state, files, check=args.check)
    except InputError as exc:
        return _refuse(str(exc))

    # 6. The Output_Scan, then --check. The scan trusts the Base_Url of this run, not the pages.
    if v2_plan is not None:
        found = scan.violations(files.files, repo_url, base_url=base_url, privacy=scan_privacy,
                                scripts=site2.site_scripts(plan), repo_anchor=True)
    else:
        found = scan.violations(files.files, repo_url, base_url=base_url, privacy=scan_privacy)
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

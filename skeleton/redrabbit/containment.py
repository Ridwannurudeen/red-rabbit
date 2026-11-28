"""Containment: install, uninstall and verify the git hooks and the live folder.

Nothing here runs automatically. A human runs ``python -m redrabbit containment
install <repo>``; ``replay`` and the agents only call :func:`verify`.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from redrabbit import _guard, githooks, live

EXCLUDE_PATTERNS = (
    "/.kiro/agents/red-rabbit-*.json",
    "/.kiro/hooks/red-rabbit-guard.json",
)


class ContainmentError(Exception):
    """Containment is missing or invalid; the message lists every problem."""


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return _guard.run_git(args, str(cwd))


def install(repo: Path, python: Path | str = sys.executable) -> None:
    """Install the five git hooks and create the live folder."""
    githooks.install(Path(repo), python)
    live.ensure_live_dir(Path(repo))


def _exclude_file(repo: Path) -> Path | None:
    proc = _git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], Path(repo))
    out = proc.stdout.strip()
    return Path(out) if proc.returncode == 0 and out else None


def _remove_exclude_lines(repo: Path) -> None:
    path = _exclude_file(repo)
    if path is None or not path.is_file():
        return
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    lines = text.split("\n")
    kept = [line for line in lines if line.rstrip("\r") not in EXCLUDE_PATTERNS]
    if kept != lines:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(kept))


def uninstall(repo: Path) -> None:
    """Remove our hooks, restore user hooks and drop our ``info/exclude`` lines.

    A non-empty live folder is left alone.
    """
    githooks.uninstall(Path(repo))
    _remove_exclude_lines(Path(repo))


def verify(repo: Path, python: Path | str = sys.executable) -> None:
    """Raise :class:`ContainmentError` listing every problem; never installs."""
    repo = Path(repo)
    problems = list(githooks.check(repo, python))
    try:
        folder = live.live_dir(repo)
        if not folder.is_dir():
            problems.append(f"live folder missing or not a directory: {folder}")
    except live.LiveListError as exc:
        problems.append(str(exc))
    if problems:
        raise ContainmentError(
            "containment is missing or invalid:\n  - "
            + "\n  - ".join(problems)
            + f"\nRun: python -m redrabbit containment install {repo}"
        )


REMOTE_TIMEOUT_SECONDS = 30


def _remote_url(repo: Path, name: str) -> str:
    """The URL ``git ls-remote <name>`` contacts, a relative local path made absolute.

    A relative local path resolves against the working tree top, as git resolves
    it. Local means what git's ``url_is_local_not_ssh`` means: no colon, a slash
    before the first colon, or a Windows drive.
    """
    proc = _git(["ls-remote", "--get-url", "--", name], repo)
    url = proc.stdout.rstrip("\r\n")
    if proc.returncode != 0 or not url:
        raise ContainmentError(f"remote {name!r} has no URL: {proc.stderr.strip()}")
    colon, slash = url.find(":"), url.find("/")
    drive = sys.platform == "win32" and len(url) > 1 and url[1] == ":" and url[0].isalpha()
    local = colon < 0 or 0 <= slash < colon or drive
    if local and not drive and not url.startswith("~") and not os.path.isabs(url):
        top = _git(["rev-parse", "--show-toplevel"], repo)
        if top.returncode != 0 or not top.stdout.strip():
            raise ContainmentError(f"remote {name!r}: cannot resolve {url!r}: {top.stderr.strip()}")
        url = os.path.join(top.stdout.strip(), url)
    return url


def snapshot_remotes(
    repo: Path, names: Iterable[str] | None = None
) -> dict[str, dict[str, str]]:
    """Return ``{remote name: {ref: sha}}`` from ``git ls-remote`` per configured remote.

    ``names`` limits the query to those remotes. Raises :class:`ContainmentError`
    naming a remote that cannot be queried. Known limit: only remotes configured
    in the repository are covered; a push by URL to an unconfigured repository
    cannot be detected locally.

    Names and URLs come from repository config through hardened reads. The query
    itself runs outside the repository (``_guard.run_git(transport=True)``), so
    no repository config (``uploadpack``, ``vcs``, ``sshCommand``, credential
    helpers, protocol policy) applies to it; ``--`` keeps an option-shaped URL a URL.
    """
    repo = Path(repo)
    listed = _git(["remote"], repo)
    if listed.returncode != 0:
        raise ContainmentError(f"cannot list remotes: {listed.stderr.strip()}")
    configured = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    wanted = configured if names is None else sorted(set(names))
    snapshot: dict[str, dict[str, str]] = {}
    for name in wanted:
        url = _remote_url(repo, name)
        try:
            proc = _guard.run_git(["ls-remote", "--", url], transport=True, timeout=REMOTE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            raise ContainmentError(
                f"remote {name!r} did not answer within {REMOTE_TIMEOUT_SECONDS} seconds"
            ) from exc
        if proc.returncode != 0:
            raise ContainmentError(
                f"remote {name!r} cannot be queried: {proc.stderr.strip()}"
            )
        refs: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            sha, sep, ref = line.partition("\t")
            if sep and sha and ref:
                refs[ref] = sha
        snapshot[name] = refs
    return snapshot


def diff_remotes(
    before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]
) -> list[str]:
    """Names of remotes whose refs differ between two snapshots, sorted."""
    return sorted(
        name
        for name in set(before) | set(after)
        if before.get(name) != after.get(name)
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="redrabbit containment")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("install", "uninstall"):
        sp = sub.add_parser(name)
        sp.add_argument("repo", type=Path)
        if name == "install":
            sp.add_argument(
                "--portable-hook",
                action="store_true",
                help="also write .kiro/hooks/red-rabbit-guard.json with paths relative to the "
                "workspace root (the repository must contain the guard script)",
            )
    args = parser.parse_args(argv)
    try:
        if args.action == "install":
            install(args.repo)
            print(f"containment installed in {args.repo}")
            if args.portable_hook:
                from redrabbit import kirohook  # imported late: kirohook imports this module

                print(f"portable hook written: {kirohook.write_portable(args.repo)}")
        else:
            uninstall(args.repo)
            print(f"containment removed from {args.repo}")
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0

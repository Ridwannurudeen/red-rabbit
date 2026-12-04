"""Build the Context_Dir: ``python -m livedrill.context --repo . --out build/ctx``.

The Context_Dir is everything the image and the service need from the repository, taken at the
pin of the self-drill exhibit and checked against ``pin.json`` on the way:

    manifest.json            sha256 of every file below (format ``rr-livedrill-context/1``)
    tree/                    ``skeleton/`` and ``.kiro/`` of the pinned commit, as raw blobs
    after/test_parser.py     the hardened tests of ``after_setup``
    setup/pytest.ini         the exhibit's pytest.ini for "Tests before"
    setup-after/pytest.ini   the exhibit's pytest.ini for "Tests after"
    diffs/                   ``rabbits.json`` and the six recorded diffs
    _gate_boot.py, entry.py,
    landlock.py, seccomp.py  the ``runtime`` group, at the top level

The tree is read from the object store with ``git ls-tree`` and ``git cat-file``, so no checkout
filter, line-ending setting or working-tree edit can change a byte. A file whose sha256 differs
from ``pin.json`` stops the build (requirement 1.3).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from livedrill.pin import MANIFEST_FORMAT, MANIFEST_NAME

EXHIBIT = Path("apps") / "line" / "exhibit-self"
ROOTS = ("skeleton", ".kiro")
GIT_TIMEOUT = 120
_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_DIFF_NAME = re.compile(r"sc-rabbit-[0-9]+\.diff")
_PATH_BAD = re.compile(r"[\x00-\x1f\x7f\\:\"]")
RUNTIME = (
    ("_gate_boot.py", Path("skeleton") / "redrabbit" / "_gate_boot.py"),
    ("entry.py", Path("apps") / "livedrill" / "livedrill" / "entry.py"),
    ("wire.py", Path("apps") / "livedrill" / "livedrill" / "wire.py"),
    ("landlock.py", Path("apps") / "guarddrill" / "guarddrill" / "linuxiso" / "landlock.py"),
    ("seccomp.py", Path("apps") / "guarddrill" / "guarddrill" / "linuxiso" / "seccomp.py"),
    ("requirements-image.txt", Path("apps") / "livedrill" / "requirements-image.txt"),
)


class ContextError(Exception):
    """The Context_Dir cannot be built, and the reason."""


def _git(repo: Path, args: list[str], data: bytes | None = None) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in ("GIT_CONFIG_PARAMETERS",)}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        done = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.fsmonitor=", *args],
                              cwd=str(repo), input=data, capture_output=True, env=env,
                              timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ContextError("git could not be run") from exc
    if done.returncode != 0:
        raise ContextError("git refused: " + args[0])
    return done.stdout


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe(path: str) -> str:
    parts = path.split("/")
    if not path or path.startswith("/") or _PATH_BAD.search(path) or any(p in ("", ".", "..") for p in parts):
        raise ContextError("a path of the pinned tree is not a plain relative path")
    return path


def pinned_blobs(repo: Path, pin: str) -> dict[str, bytes]:
    """Every regular file under ``ROOTS`` at commit ``pin``, as raw bytes."""
    if not _OID.fullmatch(pin):
        raise ContextError("the pin is not a full commit id")
    if _git(repo, ["cat-file", "-t", pin]).strip() != b"commit":
        raise ContextError("the pin is not a commit of the repository")
    listing = _git(repo, ["ls-tree", "-r", "-z", "--full-tree", pin, "--", *ROOTS]).decode("utf-8")
    entries: list[tuple[str, str]] = []
    for row in filter(None, listing.split("\0")):
        meta, _, path = row.partition("\t")
        mode, kind, oid = meta.split(" ")
        if kind != "blob" or mode not in ("100644", "100755") or not _OID.fullmatch(oid):
            raise ContextError("the pinned tree holds an entry that is not a regular file")
        entries.append((_safe(path), oid))
    if not entries:
        raise ContextError("the pinned tree is empty")
    batch = _git(repo, ["cat-file", "--batch"], ("".join(oid + "\n" for _, oid in entries)).encode("ascii"))
    blobs: dict[str, bytes] = {}
    cursor = 0
    for path, oid in entries:
        end = batch.index(b"\n", cursor)
        head = batch[cursor:end].decode("ascii").split(" ")
        if len(head) != 3 or head[0] != oid or head[1] != "blob":
            raise ContextError("git answered out of order")
        size = int(head[2])
        blobs[path] = batch[end + 1:end + 1 + size]
        if len(blobs[path]) != size:
            raise ContextError("git answered a short blob")
        cursor = end + 1 + size + 1
    return blobs


def _write(root: Path, rel: str, data: bytes, manifest: dict[str, dict[str, str]], group: str) -> None:
    target = root / rel if group == "runtime" else root / group / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as handle:
        handle.write(data)
    manifest[group][rel] = _sha(data)


def build(repo: Path | str, out: Path | str) -> dict:
    """Write the Context_Dir at ``out`` (which must not exist) and return its manifest."""
    repo, out = Path(repo), Path(out)
    if out.exists():
        raise ContextError("the output folder exists already")
    exhibit = repo / EXHIBIT
    try:
        pin_json = json.loads((exhibit / "pin.json").read_text(encoding="utf-8"))
        pin, files, after = pin_json["pin"], pin_json["files"], pin_json["after_setup"]
    except (OSError, KeyError, ValueError) as exc:
        raise ContextError("pin.json is not readable") from exc
    blobs = pinned_blobs(repo, pin)
    for path, digest in files.items():
        if path not in blobs or _sha(blobs[path]) != digest:
            raise ContextError("a pinned file differs from pin.json: " + path)
    hardened = (exhibit / "setup-after" / "test_parser.py.after").read_bytes()
    if _sha(hardened) != after["test_parser_sha256"]:
        raise ContextError("the hardened test_parser.py differs from pin.json")
    groups = ("tree", "after", "setup", "setup-after", "diffs", "runtime")
    manifest: dict = {"format": MANIFEST_FORMAT, "pin": pin, "after_source_commit": after["source_commit"],
                      **{g: {} for g in groups}}
    staging = out.with_name(out.name + ".partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        for path, data in sorted(blobs.items()):
            _write(staging, path, data, manifest, "tree")
        _write(staging, "test_parser.py", hardened, manifest, "after")
        for group, folder in (("setup", "setup"), ("setup-after", "setup-after")):
            _write(staging, "pytest.ini", (exhibit / folder / "pytest.ini").read_bytes(), manifest, group)
        rabbits = (exhibit / "rabbits.json").read_bytes()
        _write(staging, "rabbits.json", rabbits, manifest, "diffs")
        for entry in json.loads(rabbits.decode("utf-8"))["rabbits"]:
            if not _DIFF_NAME.fullmatch(entry["diff"]):
                raise ContextError("a diff of rabbits.json has an unexpected name")
            _write(staging, entry["diff"], (exhibit / entry["diff"]).read_bytes(), manifest, "diffs")
        for name, source in RUNTIME:
            _write(staging, name, (repo / source).read_bytes(), manifest, "runtime")
        manifest["tree_sha256"] = _sha("".join(f"{p}\0{d}\n" for p, d in sorted(manifest["tree"].items())).encode("utf-8"))
        with open(staging / MANIFEST_NAME, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(manifest, handle, indent=1, sort_keys=True)
            handle.write("\n")
        os.replace(staging, out)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m livedrill.context", description=__doc__.split("\n")[0])
    parser.add_argument("--repo", default=".", help="the repository (default: the current folder)")
    parser.add_argument("--out", required=True, help="the Context_Dir to create (must not exist)")
    args = parser.parse_args(argv)
    try:
        manifest = build(args.repo, args.out)
    except (ContextError, OSError, KeyError, ValueError) as exc:
        print(f"livedrill.context: {exc}", file=sys.stderr)
        return 2
    print(f"context written: {len(manifest['tree'])} pinned files, pin {manifest['pin'][:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

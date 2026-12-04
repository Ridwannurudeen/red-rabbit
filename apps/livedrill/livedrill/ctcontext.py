"""The offline context of the cachetools drill: ``python -m livedrill.ctcontext --clone <git repo> --out <Context_Dir>``.

The committed file ``apps/livedrill/cachetools-context/manifest.json`` binds everything the drill
takes from upstream and from this repository:

* the upstream pin (commit and tree) and the git blob id, size and SHA-256 of every file of that tree;
* the overlay of the exhibit's setup commit, rebuilt from ``apps/line/exhibit-cachetools/README.md``
  ("Running the drill"): the spec ``requirements.md`` and ``pytest.ini`` with their bytes bound;
* the four recorded diffs (SHA-256 of each) and the failing test ids of each recorded rabbit;
* the roster: the number of tests (360) and the fingerprint of their sorted node ids;
* the four pinned functions, by promise: file, owner, name, lines and the SHA-256 of their text.

Nothing is fetched. ``build`` reads the blobs from a local clone with git only (``ls-tree`` and
``cat-file``, so no checkout filter or line-ending setting can change a byte), checks each one
against the manifest and writes the Context_Dir that the image is built from. ``freeze`` writes the
manifest from a clone and the repository; it is the only function that trusts the clone.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from livedrill.context import ContextError, _OID, _git, _safe, _sha

FORMAT = "rr-ctdrill-context/1"
MANIFEST_NAME = "manifest.json"
DATA = Path(__file__).resolve().parents[1] / "cachetools-context"
EXHIBIT = Path("apps") / "line" / "exhibit-cachetools"
UPSTREAM_URL = "https://github.com/tkem/cachetools"
PIN = "eba200635273fe45b67e669b84cb45f995b27c24"
TREE = "bf6261f68aabdf19fa31ecdeef9d87bbd5d31150"
LICENSE_LINE = "Copyright (c) 2014-2026 Thomas Kemmer"
ROSTER_COUNT = 360
ROSTER_FINGERPRINT = "f33c0a473981de4aa7f73718643346d2762ff6d5d7a0327a870cbbd34af08f24"
RUNTIME_ROOTS = ("src", "tests", "LICENSE")
PYTEST_INI = b"[pytest]\npythonpath = src\n"
DIFFS = tuple(f"ct-rabbit-{k}.diff" for k in (1, 2, 3, 4))
# promise -> (file, owner class or None, function name); the owner and name are checked against the
# first hunk of the recorded diff of the promise
PROMISES = {
    "1.1": ("src/cachetools/__init__.py", "TLRUCache", "__setitem__"),
    "2.1": ("src/cachetools/__init__.py", "Cache", "__setitem__"),
    "3.1": ("src/cachetools/__init__.py", "RRCache", "popitem"),
    "4.1": ("src/cachetools/_cached.py", None, "_wrapper"),
}
RUNTIME = (
    ("ctworker.py", Path("apps") / "livedrill" / "livedrill" / "ctworker.py"),
    ("grader.py", Path("apps") / "livedrill" / "livedrill" / "grader.py"),
    ("wire.py", Path("apps") / "livedrill" / "livedrill" / "wire.py"),
    ("requirements-ct-image.txt", Path("apps") / "livedrill" / "cachetools-context" / "requirements-ct-image.txt"),
)
LICENSE_COPY = "LICENSE.txt"


def fingerprint(ids) -> str:
    """The roster fingerprint: SHA-256 of the sorted distinct node ids joined by LF (as ``grader.py``)."""
    return hashlib.sha256("\n".join(sorted(set(ids))).encode("utf-8")).hexdigest()


def find_function(source: bytes, owner: str | None, name: str) -> tuple[int, int, int, int]:
    """(first line with its decorators, last line, first body line, def line) of the one function."""
    tree = ast.parse(source)
    scope: list[ast.stmt] = tree.body
    if owner is not None:
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner]
        if len(classes) != 1:
            raise ContextError("the file has no single class " + owner)
        scope = classes[0].body
    found = [n for n in scope if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(found) != 1:
        raise ContextError("the file has no single function " + name)
    node = found[0]
    first = min([node.lineno, *[d.lineno for d in node.decorator_list]])
    return first, node.end_lineno or node.lineno, node.body[0].lineno, node.lineno


def function_text(source: bytes, owner: str | None, name: str) -> bytes:
    first, last, _body, _def = find_function(source, owner, name)
    lines = source.splitlines(keepends=True)
    return b"".join(lines[first - 1:last])


def blobs_of(clone: Path | str, pin: str = PIN) -> dict[str, tuple[str, str, bytes]]:
    """Every regular file of the pinned tree: path -> (mode, blob id, raw bytes). Git only."""
    clone = Path(clone)
    if not _OID.fullmatch(pin):
        raise ContextError("the pin is not a full commit id")
    if _git(clone, ["cat-file", "-t", pin]).strip() != b"commit":
        raise ContextError("the pin is not a commit of the clone")
    if _git(clone, ["rev-parse", pin + "^{tree}"]).decode("ascii").strip() != TREE:
        raise ContextError("the tree of the pin is not the bound tree")
    listing = _git(clone, ["ls-tree", "-r", "-z", "--full-tree", pin]).decode("utf-8")
    entries: list[tuple[str, str, str]] = []
    for row in filter(None, listing.split("\0")):
        meta, _, path = row.partition("\t")
        mode, kind, oid = meta.split(" ")
        if kind != "blob" or mode not in ("100644", "100755") or not _OID.fullmatch(oid):
            raise ContextError("the pinned tree holds an entry that is not a regular file")
        entries.append((_safe(path), mode, oid))
    batch = _git(clone, ["cat-file", "--batch"], ("".join(oid + "\n" for _, _, oid in entries)).encode("ascii"))
    out: dict[str, tuple[str, str, bytes]] = {}
    cursor = 0
    for path, mode, oid in entries:
        end = batch.index(b"\n", cursor)
        head = batch[cursor:end].decode("ascii").split(" ")
        if len(head) != 3 or head[0] != oid or head[1] != "blob":
            raise ContextError("git answered out of order")
        size = int(head[2])
        data = batch[end + 1:end + 1 + size]
        if len(data) != size:
            raise ContextError("git answered a short blob")
        out[path] = (mode, oid, data)
        cursor = end + 1 + size + 1
    return out


def load_manifest(data_dir: Path | str = DATA) -> dict:
    with open(Path(data_dir) / MANIFEST_NAME, encoding="utf-8") as handle:
        manifest = json.load(handle)
    if manifest.get("format") != FORMAT:
        raise ContextError("the committed manifest has another format")
    return manifest


def _recorded(repo: Path) -> dict[str, dict]:
    record = json.loads((repo / EXHIBIT / "results" / "drill-record.json").read_text(encoding="utf-8"))
    rabbits = json.loads((repo / EXHIBIT / "rabbits.json").read_text(encoding="utf-8"))["rabbits"]
    by_rabbit = {r["rabbit_id"]: r["promise_id"] for r in record["rabbits"]}
    out: dict[str, dict] = {}
    for k, entry in enumerate(rabbits, start=1):
        rid = f"ct-rabbit-{k}"
        failing: dict[str, list[str]] = {}
        for item in record["answers"]:
            if item["rabbit_id"] == rid and item["seed"] == 0:
                failing[item["gate"]] = sorted(item["answer"]["detail"]["failing_test_ids"])
        if by_rabbit[rid] != entry["criterion"] or set(failing) != {"examples", "full"}:
            raise ContextError("the record and rabbits.json disagree")
        # a test that depends on the random eviction of RRCache can fail in one arm and pass in the other
        optional = sorted(set(failing["examples"]) ^ set(failing["full"]))
        out[entry["criterion"]] = {"rabbit": rid, "diff": entry["diff"], "failing": failing, "optional": optional}
    return out


def freeze(clone: Path | str, repo: Path | str) -> dict:
    """The committed manifest, computed from a clone of upstream and from this repository."""
    repo = Path(repo)
    blobs = blobs_of(clone)
    manifest: dict = {
        "format": FORMAT,
        "upstream": {"name": "cachetools", "url": UPSTREAM_URL, "commit": PIN, "tree": TREE,
                     "licence": "MIT", "copyright": LICENSE_LINE},
        "blobs": {p: {"mode": m, "oid": o, "size": len(d), "sha256": _sha(d)} for p, (m, o, d) in sorted(blobs.items())},
        "runtime_roots": list(RUNTIME_ROOTS),
    }
    spec = (repo / EXHIBIT / "spec" / "requirements.md").read_bytes()
    manifest["overlay"] = {
        "source": "apps/line/exhibit-cachetools/README.md, Running the drill (the Linux commands)",
        "spec": {"path": ".kiro/specs/cachetools-docs/requirements.md",
                 "from": "apps/line/exhibit-cachetools/spec/requirements.md", "sha256": _sha(spec)},
        "pytest_ini": {"path": "pytest.ini", "text": PYTEST_INI.decode("ascii"), "sha256": _sha(PYTEST_INI)},
    }
    diffs = {}
    for name in (*DIFFS, "rabbits.json"):
        diffs[name] = _sha((repo / EXHIBIT / name).read_bytes())
    manifest["diffs"] = diffs
    manifest["recorded"] = _recorded(repo)
    promises = {}
    for pid, (path, owner, name) in PROMISES.items():
        data = blobs[path][2]
        first, last, body, def_line = find_function(data, owner, name)
        promises[pid] = {"file": path, "owner": owner or "", "name": name, "first_line": first, "def_line": def_line,
                         "body_line": body, "end_line": last, "function_sha256": _sha(function_text(data, owner, name)),
                         "file_sha256": _sha(data)}
    manifest["promises"] = promises
    manifest["roster"] = {"count": ROSTER_COUNT, "fingerprint": ROSTER_FINGERPRINT,
                          "rule": "SHA-256 of the sorted distinct node ids of a collection of tests/ from the tree root, joined by LF"}
    manifest["licence_file"] = {"name": LICENSE_COPY, "sha256": _sha(blobs["LICENSE"][2])}
    return manifest


def write_manifest(manifest: dict, data_dir: Path | str = DATA) -> None:
    with open(Path(data_dir) / MANIFEST_NAME, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, indent=1, sort_keys=True)
        handle.write("\n")


def check_clone(manifest: dict, blobs: dict[str, tuple[str, str, bytes]]) -> None:
    """Every blob equals the manifest (id, size and SHA-256), and no file is missing or extra."""
    want = manifest["blobs"]
    if set(want) != set(blobs):
        raise ContextError("the clone's tree and the manifest list different files")
    for path, (mode, oid, data) in blobs.items():
        row = want[path]
        if (row["mode"], row["oid"], row["size"], row["sha256"]) != (mode, oid, len(data), _sha(data)):
            raise ContextError("a pinned file differs from the manifest: " + path)


def build(clone: Path | str, repo: Path | str, out: Path | str, data_dir: Path | str = DATA) -> dict:
    """Write the Context_Dir at ``out`` (which must not exist) and return its manifest."""
    clone, repo, out, data_dir = Path(clone), Path(repo), Path(out), Path(data_dir)
    if out.exists():
        raise ContextError("the output folder exists already")
    manifest = load_manifest(data_dir)
    blobs = blobs_of(clone, manifest["upstream"]["commit"])
    check_clone(manifest, blobs)
    exhibit = repo / EXHIBIT
    spec = (exhibit / "spec" / "requirements.md").read_bytes()
    if _sha(spec) != manifest["overlay"]["spec"]["sha256"]:
        raise ContextError("the spec differs from the manifest")
    if _sha(PYTEST_INI) != manifest["overlay"]["pytest_ini"]["sha256"] \
            or PYTEST_INI.decode("ascii") != manifest["overlay"]["pytest_ini"]["text"]:
        raise ContextError("pytest.ini differs from the manifest")
    licence = (data_dir / LICENSE_COPY).read_bytes()
    if _sha(licence) != manifest["licence_file"]["sha256"] or licence != blobs["LICENSE"][2]:
        raise ContextError("the licence copy differs from the upstream licence")
    built: dict[str, dict[str, str]] = {g: {} for g in ("tree", "spec", "diffs", "runtime", "notice")}
    staging = out.with_name(out.name + ".partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    def put(group: str, rel: str, data: bytes, top: bool = False) -> None:
        target = staging / rel if top else staging / group / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as handle:
            handle.write(data)
        built[group][rel] = _sha(data)

    try:
        for path, (_m, _o, data) in sorted(blobs.items()):
            if path.split("/")[0] in RUNTIME_ROOTS:
                put("tree", path, data)
        put("tree", "pytest.ini", PYTEST_INI)
        put("spec", "requirements.md", spec)
        for name in manifest["diffs"]:
            data = (exhibit / name).read_bytes()
            if _sha(data) != manifest["diffs"][name]:
                raise ContextError("a diff differs from the manifest: " + name)
            put("diffs", name, data)
        for name, source in RUNTIME:
            put("runtime", name, (repo / source).read_bytes(), top=True)
        put("notice", LICENSE_COPY, licence, top=True)
        put("notice", "NOTICE.md", (data_dir / "NOTICE.md").read_bytes(), top=True)
        manifest["built"] = built
        manifest["tree_sha256"] = _sha("".join(f"{p}\0{d}\n" for p, d in sorted(built["tree"].items())).encode("utf-8"))
        with open(staging / MANIFEST_NAME, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(manifest, handle, indent=1, sort_keys=True)
            handle.write("\n")
        os.replace(staging, out)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m livedrill.ctcontext", description=__doc__.split("\n")[0])
    parser.add_argument("--clone", required=True, help="a local git clone of upstream cachetools (read with git only)")
    parser.add_argument("--repo", default=".", help="this repository (default: the current folder)")
    parser.add_argument("--out", help="the Context_Dir to create (must not exist)")
    parser.add_argument("--freeze", action="store_true", help="rewrite the committed manifest from the clone (maintainers only)")
    args = parser.parse_args(argv)
    try:
        if args.freeze:
            write_manifest(freeze(args.clone, args.repo))
            print("manifest written")
            return 0
        if not args.out:
            parser.error("--out is required")
        manifest = build(args.clone, args.repo, args.out)
    except (ContextError, OSError, KeyError, ValueError) as exc:
        print(f"livedrill.ctcontext: {exc}", file=sys.stderr)
        return 2
    print(f"context written: {len(manifest['built']['tree'])} files, pin {manifest['upstream']['commit'][:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

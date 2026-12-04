"""Read a cachetools Context_Dir (built by ``ctcontext``) and check it: the pinned files, the four pinned
functions and the four recorded diffs. Everything the handler needs from upstream comes through here."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from livedrill.context import ContextError, _sha
from livedrill.ctcontext import FORMAT, PIN, function_text

MANIFEST_NAME = "manifest.json"


@dataclass(frozen=True)
class Promise:
    id: str
    file: str
    owner: str
    name: str
    first_line: int  # the first line of the definition, with its decorators
    def_line: int
    body_line: int  # the first statement of the body
    end_line: int

    @property
    def label(self) -> str:
        return (self.owner + "." if self.owner else "") + self.name


@dataclass(frozen=True)
class CtPin:
    root: str
    manifest: dict
    files: dict[str, bytes]  # the editable files, as pinned
    promises: dict[str, Promise]
    recorded: dict[str, dict]
    diffs: dict[str, str]  # diff name -> text
    roster_count: int
    roster_fingerprint: str


def load_ctpin(ctx: str | Path) -> CtPin:
    root = Path(ctx)
    try:
        manifest = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContextError("the manifest is not readable") from exc
    if manifest.get("format") != FORMAT or manifest["upstream"]["commit"] != PIN or "built" not in manifest:
        raise ContextError("the manifest is not a built cachetools Context_Dir")
    for group, rows in manifest["built"].items():
        for rel, digest in rows.items():
            top = group in ("runtime", "notice")
            path = root / rel if top else root / group / rel
            try:
                data = path.read_bytes()
            except OSError as exc:
                raise ContextError("a file of the Context_Dir is missing: " + rel) from exc
            if _sha(data) != digest:
                raise ContextError("a file of the Context_Dir differs from the manifest: " + rel)
    for rel, row in manifest["blobs"].items():
        if rel in manifest["built"]["tree"] and manifest["built"]["tree"][rel] != row["sha256"]:
            raise ContextError("a file of the tree differs from the upstream blob: " + rel)
    files: dict[str, bytes] = {}
    promises: dict[str, Promise] = {}
    for pid, row in manifest["promises"].items():
        data = files.get(row["file"])
        if data is None:
            data = (root / "tree" / row["file"]).read_bytes()
            files[row["file"]] = data
        if _sha(data) != row["file_sha256"] or _sha(function_text(data, row["owner"] or None, row["name"])) != row["function_sha256"]:
            raise ContextError("a pinned function differs from the manifest: " + pid)
        promises[pid] = Promise(pid, row["file"], row["owner"], row["name"], row["first_line"], row["def_line"],
                                row["body_line"], row["end_line"])
    diffs = {name: (root / "diffs" / name).read_bytes().decode("utf-8") for name in manifest["diffs"] if name.endswith(".diff")}
    return CtPin(str(root), manifest, files, promises, manifest["recorded"], diffs, manifest["roster"]["count"],
                 manifest["roster"]["fingerprint"])

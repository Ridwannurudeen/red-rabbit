"""The frozen launch policy carried to the Census-owned bwrap launcher.

A ``LaunchPolicy`` is the immutable, canonical description of the one Label that a
runtime ``bwrap`` launch is allowed to touch. The census parent freezes it from the
*original* environment (real home, SSH socket, credential folders, the checkout and
the Private_Folder), before any child HOME or environment sanitation, and ships it
to the launcher as a strict, bounded JSON string on the launcher's own argument list.

Nothing here reads the environment, resolves a path or starts a process: the builder
is handed the roots it should freeze, so the one place that knows the real roots (the
parent gate) stays the only place that reads them. The launcher never reconstructs a
root from a sanitised child HOME; it uses this policy and nothing else.

Version 2 adds the field ``landlock`` (``required`` or ``opt-out``). The one opt-out is
carried here and nowhere else: the launcher reads it from this policy only, so no environment
variable or file can turn it on. A version 1 policy is refused.

Pure, standard library only, and the comparisons are on normalised POSIX strings, so
the module imports and runs on any host (the launcher itself is Linux-only).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from guarddrill.census import sandbox

POLICY_VERSION = 2
LANDLOCK_MODES = ("required", "opt-out")

# Bounds on the policy JSON. The parent builds the policy, so these are defence in
# depth: a value outside them is a programming error and fails closed.
MAX_POLICY_BYTES = 65536
MAX_LIST_ITEMS = 512
MAX_STRING_BYTES = 4096

_LABEL_RE = re.compile(r"^C\d{2,3}$")
_FIELDS = ("version", "label", "work", "scratch_roots", "protected",
           "ancestor_only", "host_tmp", "home", "import_root", "landlock")
_LIST_FIELDS = ("scratch_roots", "protected", "ancestor_only")
_STR_FIELDS = ("label", "work", "host_tmp", "home", "import_root")


class PolicyError(ValueError):
    """The policy JSON is missing, malformed, oversized or off schema."""


def _is_absolute(value: str) -> bool:
    """A normalised absolute path: POSIX ``/...`` or the drive form on Windows."""
    return value.startswith("/") or (len(value) >= 2 and value[1] == ":")


@dataclass(frozen=True)
class LaunchPolicy:
    """The frozen, canonical boundary for one Label's runtime launches.

    Every path is an absolute, normalised POSIX string. ``work`` is the Label folder
    for the argument-list allowlist (every bind inside it must lie in a scratch root).
    ``scratch_roots`` are the Label's writable folders (its ``TMPDIR`` and working
    folder). ``protected`` and ``ancestor_only`` are the full Protected_Location set
    and the Work ancestors that carry no other role, exactly as ``sandbox.check_argv``
    expects them. ``host_tmp`` is the census host temporary folder, ``home`` the
    Label's fresh HOME and ``import_root`` the Trusted_Import_Root.
    """

    version: int
    label: str
    work: str
    scratch_roots: tuple[str, ...]
    protected: tuple[str, ...]
    ancestor_only: tuple[str, ...]
    host_tmp: str
    home: str
    import_root: str
    landlock: str = "required"

    def to_json(self) -> str:
        data = {
            "version": self.version,
            "label": self.label,
            "work": self.work,
            "scratch_roots": list(self.scratch_roots),
            "protected": list(self.protected),
            "ancestor_only": list(self.ancestor_only),
            "host_tmp": self.host_tmp,
            "home": self.home,
            "import_root": self.import_root,
            "landlock": self.landlock,
        }
        text = json.dumps(data, sort_keys=True, separators=(",", ":"))
        if len(text.encode("utf-8")) > MAX_POLICY_BYTES:
            raise PolicyError("the launch policy is larger than the bound")
        return text

    @classmethod
    def from_json(cls, text: str) -> "LaunchPolicy":
        """Parse and strictly validate a policy JSON string. Fails closed."""
        if not isinstance(text, str):
            raise PolicyError("the launch policy is not a string")
        raw = text.encode("utf-8")
        if not raw or len(raw) > MAX_POLICY_BYTES:
            raise PolicyError("the launch policy is empty or larger than the bound")
        try:
            data = json.loads(text)
        except ValueError as error:
            raise PolicyError("the launch policy is not valid JSON: %s" % error) from None
        if not isinstance(data, dict):
            raise PolicyError("the launch policy is not a JSON object")
        unknown = set(data) - set(_FIELDS)
        if unknown:
            raise PolicyError("the launch policy holds unknown keys: %s" % ", ".join(sorted(unknown)))
        missing = set(_FIELDS) - set(data)
        if missing:
            raise PolicyError("the launch policy is missing keys: %s" % ", ".join(sorted(missing)))
        if data["version"] != POLICY_VERSION:
            raise PolicyError("the launch policy version is not %d" % POLICY_VERSION)
        if data["landlock"] not in LANDLOCK_MODES:
            raise PolicyError("the launch policy landlock mode is not required or opt-out")
        label = data["label"]
        if not isinstance(label, str) or _LABEL_RE.fullmatch(label) is None:
            raise PolicyError("the launch policy label is not a Label")
        for field in _STR_FIELDS:
            value = data[field]
            if not isinstance(value, str) or not value:
                raise PolicyError("the launch policy field %r is not a non-empty string" % field)
            if len(value.encode("utf-8")) > MAX_STRING_BYTES:
                raise PolicyError("the launch policy field %r is too long" % field)
        lists: dict[str, tuple[str, ...]] = {}
        for field in _LIST_FIELDS:
            value = data[field]
            if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
                raise PolicyError("the launch policy field %r is not a bounded list" % field)
            items: list[str] = []
            for item in value:
                if not isinstance(item, str) or not item:
                    raise PolicyError("the launch policy field %r holds a non-string" % field)
                if len(item.encode("utf-8")) > MAX_STRING_BYTES:
                    raise PolicyError("the launch policy field %r holds a path that is too long" % field)
                items.append(item)
            lists[field] = tuple(items)
        if not lists["scratch_roots"]:
            raise PolicyError("the launch policy declares no scratch root")
        policy = cls(
            version=POLICY_VERSION, label=label, work=data["work"],
            scratch_roots=lists["scratch_roots"], protected=lists["protected"],
            ancestor_only=lists["ancestor_only"], host_tmp=data["host_tmp"],
            home=data["home"], import_root=data["import_root"], landlock=data["landlock"],
        )
        policy._check_shape()
        return policy

    def _check_shape(self) -> None:
        """Every string is already normalised and absolute, and the scratch roots lie
        inside the Label folder. A policy that fails this never reaches a launch. The
        absolute form is POSIX (``/...``) on the Linux target; the drive-absolute form
        that ``sandbox._norm`` yields on Windows is accepted so the builder is testable
        off Linux."""
        work = sandbox._norm(self.work)
        for field in ("work", "host_tmp", "home", "import_root"):
            value = getattr(self, field)
            if sandbox._norm(value) != value or not _is_absolute(value):
                raise PolicyError("the launch policy field %r is not a normalised absolute path" % field)
        for group in ("scratch_roots", "protected", "ancestor_only"):
            for value in getattr(self, group):
                if sandbox._norm(value) != value or not _is_absolute(value):
                    raise PolicyError(
                        "the launch policy %s holds a path that is not normalised and absolute" % group)
        for root in self.scratch_roots:
            if root == work or not sandbox._inside(root, work) or root == "/":
                raise PolicyError("a scratch root is not a folder strictly inside the Label folder")


def _canon(path: object) -> str:
    """The canonical POSIX spelling of ``path`` (realpath on Linux, normalised else)."""
    return sandbox._real(path)


def build_policy(
    label: str,
    work: Path | str,
    out: Path | str,
    repo_root: Path | str,
    environ: Mapping[str, str],
    *,
    host_tmp: Path | str,
    import_root: Path | str,
    home: Path | str | None = None,
    landlock: str = "required",
) -> LaunchPolicy:
    """Freeze the launch policy for ``label`` from the *original* roots.

    ``environ`` must be the census process environment (real home, ``SSH_AUTH_SOCK``),
    read before any child HOME sanitation. ``out`` is the Private_Folder, ``repo_root``
    the Red Rabbit checkout. ``host_tmp`` is the census host temporary folder and
    ``import_root`` the Trusted_Import_Root. The scratch roots and the HOME are the
    Label's ``<Label>-tmp``, ``<Label>-cwd`` and ``<Label>-home`` folders.
    """
    if _LABEL_RE.fullmatch(label) is None:
        raise PolicyError("not a Label: %r" % label)
    if landlock not in LANDLOCK_MODES:
        raise PolicyError("the landlock mode is not required or opt-out: %r" % (landlock,))
    work_path = Path(work)
    # Hard roots and Work ancestors only. The current Label's own folders already exist
    # when the policy is frozen, so the Work-content scan of ``protected_locations`` would
    # wrongly list the Label's scratch as another Label's folder. The argument-list
    # allowlist refuses every non-scratch folder of the Work_Folder through
    # ``scratch_roots`` and the Label-folder rule, so no Label folder is needed here. This
    # matches the startup gate, which sees an empty Work_Folder and therefore no Labels.
    hard, ancestors, _labels = sandbox._role_split(work, out, repo_root, environ, None)
    protected = [sandbox._norm(p) for p in sandbox._unique([*hard, *ancestors])]
    hard_set = {sandbox._norm(h) for h in hard}
    ancestor_only = [sandbox._norm(p) for p in sandbox._unique(ancestors)
                     if sandbox._norm(p) not in hard_set]
    scratch_roots = [_canon(work_path / (label + "-tmp")), _canon(work_path / (label + "-cwd"))]
    home_path = home if home is not None else work_path / (label + "-home")
    policy = LaunchPolicy(
        version=POLICY_VERSION,
        label=label,
        work=_canon(work),
        scratch_roots=tuple(dict.fromkeys(scratch_roots)),
        protected=tuple(dict.fromkeys(protected)),
        ancestor_only=tuple(dict.fromkeys(ancestor_only)),
        host_tmp=_canon(host_tmp),
        home=_canon(home_path),
        import_root=_canon(import_root),
        landlock=landlock,
    )
    policy._check_shape()
    return policy


def argv_prefix(policy: LaunchPolicy, python: str, module: str = "guarddrill.census.launcher"
                ) -> tuple[str, ...]:
    """The launcher prefix that the Engine prepends to every guard command.

    ``python -P -m guarddrill.census.launcher --policy-json <JSON> --``. The policy is
    inline and immutable on the argument list, so no policy file can be swapped under it.
    """
    return (python, "-P", "-m", module, "--policy-json", policy.to_json(), "--")


def argv_prefix_with_receipt(policy: LaunchPolicy, python: str, receipt_dir: object, nonce: str,
                             identity: str = "",
                             module: str = "guarddrill.census.launcher") -> tuple[str, ...]:
    """The launcher prefix plus the per-call trusted receipt directory, nonce and identity.

    The supervisor launcher writes its completion receipt to ``receipt_dir`` (a directory
    the gate adapter created outside every sandbox bind source) with this ``nonce`` and
    ``identity`` (gate and rabbit). All are inline on the argument list, immutable for the
    call.
    """
    return (python, "-P", "-m", module, "--policy-json", policy.to_json(),
            "--receipt-dir", str(receipt_dir), "--receipt-nonce", nonce,
            "--receipt-identity", identity, "--")


def command_after(argv: Sequence[str]) -> list[str] | None:
    """Parse the launcher's own argument list: ``--policy-json <JSON> -- COMMAND...``.

    Returns the command, or ``None`` when the shape is wrong. The policy JSON is not
    parsed here (the caller parses it with ``LaunchPolicy.from_json``).
    """
    items = list(argv)
    if len(items) < 3 or items[0] != "--policy-json":
        return None
    if items[2] != "--":
        return None
    return items[3:]


def policy_json_of(argv: Sequence[str]) -> str | None:
    items = list(argv)
    if len(items) < 3 or items[0] != "--policy-json" or items[2] != "--":
        return None
    return items[1]

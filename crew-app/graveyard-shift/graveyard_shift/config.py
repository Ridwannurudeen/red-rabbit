"""The app's config: schema, validation and loading. Nothing here starts a process or writes a file."""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ALLOWED_GATES = ("examples", "full", "reviewer")
CREDIT_GATES = ("reviewer",)
DEFAULT_GATES = ("examples", "full")
ALLOWED_KEYS = (
    "repo", "spec", "rabbits", "out_dir", "gates", "seeds",
    "label", "timeout_secs", "keep_runs", "python",
)
CONFIG_ENV = "GRAVEYARD_SHIFT_CONFIG"
MAX_TEXT = 1024
MAX_CONFIG_BYTES = 65536
MAX_SEEDS = 5
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")
_PYTHON_NAME = re.compile(r"python(\d+(\.\d+)*)?(\.exe)?", re.IGNORECASE)
_NETWORK_FSTYPES = ("nfs", "nfs4", "cifs", "smb", "smbfs", "smb3", "afs", "ncpfs", "fuse.sshfs", "davfs")
_DRIVE_REMOTE = 4


class ConfigError(ValueError):
    """The config is not acceptable. The message names the key and the reason, never a path."""


@dataclass(frozen=True)
class Config:
    repo: Path
    spec: str
    rabbits: Path
    out_dir: Path
    gates: tuple[str, ...]
    seeds: tuple[int, ...]
    label: str
    timeout_secs: int
    keep_runs: int
    python: str

    @property
    def uses_credits(self) -> bool:
        return any(g in CREDIT_GATES for g in self.gates)

    def summary(self) -> dict:
        """A description that holds no absolute path."""
        return {
            "label": self.label,
            "spec": self.spec,
            "gates": list(self.gates),
            "seeds": list(self.seeds),
            "uses_credits": self.uses_credits,
            "timeout_secs": self.timeout_secs,
            "keep_runs": self.keep_runs,
        }


# ---------------------------------------------------------------- network paths

def _drive_type(root: str) -> int:
    import ctypes

    return int(ctypes.windll.kernel32.GetDriveTypeW(root))  # type: ignore[attr-defined]


def _mount_table() -> list[tuple[str, str]]:
    try:
        with open("/proc/mounts", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return []
    table = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 3:
            table.append((parts[1].replace("\\040", " "), parts[2]))
    return table


def is_network_path(text: str) -> bool:
    """True for UNC and device paths, drives of remote type, and Linux network mounts."""
    flat = text.replace("/", "\\")
    if flat.startswith("\\\\"):
        return True
    if os.name == "nt":
        drive = os.path.splitdrive(text)[0]
        if len(drive) == 2 and drive[1] == ":":
            try:
                return _drive_type(drive + "\\") == _DRIVE_REMOTE
            except Exception:  # noqa: BLE001 - fail closed when the drive cannot be classified
                return True
        return False
    if text.startswith("/"):
        best = ("", "")
        for mount, fstype in _mount_table():
            norm = mount.rstrip("/")
            if (text == norm or text.startswith(norm + "/") or norm == "") and len(mount) >= len(best[0]):
                best = (mount, fstype)
        return best[1] in _NETWORK_FSTYPES
    return False


# ---------------------------------------------------------------- field checks

def _text(key: str, value: object) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{key}: must be a string")
    if value == "" or value.strip() == "":
        raise ConfigError(f"{key}: must not be empty")
    if len(value) > MAX_TEXT:
        raise ConfigError(f"{key}: longer than {MAX_TEXT} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ConfigError(f"{key}: holds a control character")
    return value


def _abs_path(key: str, value: object) -> Path:
    text = _text(key, value)
    if is_network_path(text):
        raise ConfigError(f"{key}: a network path is not allowed")
    path = Path(text)
    if not path.is_absolute():
        raise ConfigError(f"{key}: must be an absolute path")
    return path


def _resolved(key: str, path: Path, strict: bool) -> Path:
    try:
        real = path.resolve(strict=strict)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigError(f"{key}: cannot be resolved") from exc
    if is_network_path(str(real)):
        raise ConfigError(f"{key}: resolves to a network path, which is not allowed")
    return real


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _int(key: str, value: object, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{key}: must be an integer")
    if not low <= value <= high:
        raise ConfigError(f"{key}: must be between {low} and {high}")
    return value


def _check_repo(value: object) -> tuple[Path, Path]:
    path = _abs_path("repo", value)
    real = _resolved("repo", path, strict=False)
    if not real.exists():
        raise ConfigError("repo: does not exist")
    if not real.is_dir():
        raise ConfigError("repo: is not a folder")
    if not (real / ".git").exists():
        raise ConfigError("repo: holds no .git entry, so it is not a git repository")
    return path, real


def _check_spec(value: object, repo_real: Path) -> str:
    text = _text("spec", value).replace("\\", "/")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text) or ":" in text.split("/")[0]:
        raise ConfigError("spec: must be a path inside the repository, not an absolute path")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts:
        raise ConfigError("spec: must name a folder inside the repository")
    if any(p == ".." for p in parts):
        raise ConfigError("spec: must not contain '..'")
    if parts[0].startswith("-"):
        raise ConfigError("spec: must not start with '-'")
    rel = "/".join(parts)
    target = _resolved("spec", repo_real / rel, strict=False)
    if not _is_inside(target, repo_real) or target == repo_real:
        raise ConfigError("spec: resolves outside the repository")
    if not target.is_dir():
        raise ConfigError("spec: is not a folder in the repository")
    return rel


def _check_rabbits(value: object) -> Path:
    path = _abs_path("rabbits", value)
    real = _resolved("rabbits", path, strict=False)
    if not real.exists():
        raise ConfigError("rabbits: does not exist")
    if not real.is_dir():
        raise ConfigError("rabbits: is not a folder")
    return real


def _check_gates(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigError("gates: must be a non-empty list of gate names")
    for g in value:
        if not isinstance(g, str):
            raise ConfigError("gates: every entry must be a string")
        if g not in ALLOWED_GATES:
            raise ConfigError("gates: not an allowed gate (allowed: " + ", ".join(ALLOWED_GATES) + ")")
    return tuple(g for g in ALLOWED_GATES if g in value)


def _check_seeds(value: object) -> tuple[int, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_SEEDS:
        raise ConfigError(f"seeds: must be a list of 1 to {MAX_SEEDS} integers")
    out: list[int] = []
    for s in value:
        n = _int("seeds", s, 0, 2**31 - 1)
        if n not in out:
            out.append(n)
    return tuple(out)


def _check_out_dir(value: object, repo_real: Path) -> Path:
    path = _abs_path("out_dir", value)
    real = _resolved("out_dir", path, strict=False)
    if real.parent == real:
        raise ConfigError("out_dir: must not be a filesystem root")
    if real.exists() and not real.is_dir():
        raise ConfigError("out_dir: exists and is not a folder")
    if _is_inside(real, repo_real):
        raise ConfigError("out_dir: must not be inside the repository")
    if _is_inside(repo_real, real):
        raise ConfigError("out_dir: must not contain the repository")
    return real


def _check_python(value: object) -> str:
    path = _abs_path("python", value)
    real = _resolved("python", path, strict=False)
    if not real.is_file():
        raise ConfigError("python: is not a file")
    if not _PYTHON_NAME.fullmatch(path.name):
        raise ConfigError("python: the file name must look like python, python3 or python3.12")
    return str(path)


def _default_label(repo_real: Path) -> str:
    name = repo_real.name
    return name if _LABEL.fullmatch(name) else "repository"


def default_config_path() -> Path:
    env = os.environ.get(CONFIG_ENV)
    if env:
        return Path(env)
    return Path.home() / ".graveyard-shift" / "config.json"


def default_out_dir() -> Path:
    return Path.home() / ".graveyard-shift" / "out"


def validate_config(raw: object) -> Config:
    """Check a parsed config and return it as a Config. Raises ConfigError. Starts nothing."""
    if not isinstance(raw, dict):
        raise ConfigError("config: must be a JSON object")
    unknown = [k for k in raw if k not in ALLOWED_KEYS]
    if unknown:
        raise ConfigError("config: unknown key (allowed: " + ", ".join(ALLOWED_KEYS) + ")")
    for key in ("repo", "spec", "rabbits"):
        if key not in raw:
            raise ConfigError(f"{key}: is required")
    repo_path, repo_real = _check_repo(raw["repo"])
    spec = _check_spec(raw["spec"], repo_real)
    rabbits = _check_rabbits(raw["rabbits"])
    if "out_dir" in raw:
        out_dir = _check_out_dir(raw["out_dir"], repo_real)
    else:
        out_dir = _check_out_dir(str(default_out_dir()), repo_real)
    gates = _check_gates(raw["gates"]) if "gates" in raw else DEFAULT_GATES
    seeds = _check_seeds(raw["seeds"]) if "seeds" in raw else (0,)
    if "label" in raw:
        label = _text("label", raw["label"])
        if not _LABEL.fullmatch(label):
            raise ConfigError("label: use 1 to 40 letters, digits, spaces, dots, dashes or underscores")
    else:
        label = _default_label(repo_real)
    timeout_secs = _int("timeout_secs", raw["timeout_secs"], 60, 21600) if "timeout_secs" in raw else 3600
    keep_runs = _int("keep_runs", raw["keep_runs"], 2, 365) if "keep_runs" in raw else 30
    python = _check_python(raw["python"]) if "python" in raw else sys.executable
    return Config(
        repo=repo_real, spec=spec, rabbits=rabbits, out_dir=out_dir, gates=gates,
        seeds=seeds, label=label, timeout_secs=timeout_secs, keep_runs=keep_runs, python=python,
    )


def load_config(path: Path | str | None = None) -> Config:
    """Read the config file (default: the env path or ~/.graveyard-shift/config.json) and validate it."""
    target = Path(path) if path is not None else default_config_path()
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise ConfigError("config: the config file cannot be read") from exc
    if size > MAX_CONFIG_BYTES:
        raise ConfigError("config: the config file is larger than 64 KiB")
    try:
        with open(target, encoding="utf-8") as fh:
            raw = json.load(fh)
    except RecursionError as exc:
        raise ConfigError("config: the config file is JSON nested too deeply") from exc
    except (OSError, ValueError) as exc:
        raise ConfigError("config: the config file is not readable JSON") from exc
    return validate_config(raw)

"""The allowlist behind the claim scrubber and the report verifier.

A claim is the one free-text field of a report. A word of a claim may be kept only when it is a
number, a Python builtin, a word of the vendored wordlist, a tracked path of the repository, or a
name that a ``tokenize`` pass finds in the repository's own source. Local names win over all of
that: the user name and every folder name of a private path are denied, even when they are also
ordinary words.
"""

from __future__ import annotations

import getpass
import io
import os
import re
import subprocess
import tokenize
from pathlib import Path

from .words import is_word

MAX_TRACKED = 3000
MAX_SOURCE_BYTES = 200_000
MAX_SOURCE_FILES = 400
MAX_NAMES = 30_000
MAX_PATH_LEN = 120
SMALL_DENY = 12
GIT_TIMEOUT_SECS = 20
_GENERIC = frozenset({"users", "user", "home", "tmp", "temp", "var", "usr", "opt", "root", "mnt", "etc", "lib", "bin", "private"})
_SPLIT = re.compile(r"[\\/]+")
_ATOM_SPLIT = re.compile(r"[ ._~+@()-]+")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,31}")
_SAFE_PATH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")


class Allow:
    """Immutable allowlist data. ``deny`` and ``private`` always override the allowed sets."""

    __slots__ = ("names", "paths", "words", "deny", "soft", "deny_sub", "private", "_sub_small", "_sub_lens")

    def __init__(self, names=(), paths=(), words=(), deny=(), private=()):
        # A deny entry that starts with "~" is a soft atom: an ordinary word that is also a folder name
        # of a private path. It is withheld from claims, but the fixed report text may still use it.
        entries = [d.lower() for d in deny if isinstance(d, str) and len(d) >= 2]
        self.deny = frozenset(d for d in entries if not d.startswith("~"))
        self.soft = frozenset(d[1:] for d in entries if d.startswith("~") and len(d) > 2)
        # Atoms of four or more characters are also looked for inside a word. A small set is scanned as it is;
        # a large one (a record can list many worktree paths) is looked up by substring length, so the cost of
        # one lookup is bounded by the word length and not by the number of atoms.
        self.deny_sub = frozenset(d for d in self.deny if len(d) >= 4)
        self._sub_small = tuple(sorted(self.deny_sub)) if len(self.deny_sub) <= SMALL_DENY else None
        self._sub_lens = tuple(sorted({len(d) for d in self.deny_sub}))
        self.private = tuple(sorted({p.lower() for p in private if isinstance(p, str) and len(p) >= 4}))
        self.names = frozenset(n for n in names if not self.denied(n))
        self.paths = frozenset(p for p in paths if not self.denied(p))
        self.words = frozenset(w.lower() for w in words if not self.denied(w))

    def denied(self, text: str) -> bool:
        """True when the lowercase text is a denied atom or holds a denied atom of four or more characters."""
        low = text.lower()
        if low in self.deny:
            return True
        if self._sub_small is not None:
            return any(atom in low for atom in self._sub_small)
        size_of = len(low)
        sub = self.deny_sub
        for size in self._sub_lens:
            if size > size_of:
                break
            for i in range(size_of - size + 1):
                if low[i:i + size] in sub:
                    return True
        return False

    def denied_claim(self, text: str) -> bool:
        """``denied``, and also true when the text is a soft atom (a word taken from a private path)."""
        return self.denied(text) or text.lower() in self.soft

    def extended(self, deny=(), private=()) -> "Allow":
        soft = ["~" + s for s in self.soft]
        return Allow(self.names, self.paths, self.words, (*self.deny, *soft, *deny), (*self.private, *private))


def path_atoms(value: object, user: bool = False) -> tuple[set, set]:
    """Deny atoms and private strings for one path. ``user`` marks the last folder as a user name."""
    text = str(value)
    parts = [p for p in _SPLIT.split(text) if p]
    deny: set = set()
    private = {text.replace("\\", "/").lower().rstrip("/")}
    for k, part in enumerate(parts):
        low = part.lower()
        if re.fullmatch(r"[a-z]:", low) or low in _GENERIC:
            continue
        is_user = user and k == len(parts) - 1
        if len(low) >= 2:
            deny.add(low if is_user or not is_word(low) else "~" + low)
        for atom in _ATOM_SPLIT.split(low):
            if len(atom) >= 3 and (is_user or not is_word(atom)):
                deny.add(atom)
            elif len(atom) >= 3:
                deny.add("~" + atom)
            elif len(atom) >= 2 and is_user:
                deny.add(atom)
    return deny, private


def _user_names() -> set:
    names = set()
    try:
        names.add(getpass.getuser())
    except Exception:  # no user database entry, no env: nothing to add
        pass
    for key in ("USERNAME", "USER", "LOGNAME"):
        value = os.environ.get(key)
        if value:
            names.add(value)
    try:
        names.add(Path.home().name)
    except (RuntimeError, OSError):
        pass
    return {n for n in names if n}


def _local_denials(paths=(), public=frozenset()) -> tuple[set, set]:
    """Deny atoms and private strings of the user, the home folder and the given paths. An atom that
    is also a folder or file name tracked in the repository (``public``) is not denied, unless it is
    the user name or a part of it."""
    deny: set = set()
    private: set = set()
    for name in _user_names():
        d, p = path_atoms(name, user=True)
        deny |= d
    try:
        d, p = path_atoms(Path.home(), user=True)
        deny |= d
        private |= p
    except (RuntimeError, OSError):
        pass
    user = set(deny)
    for path in paths:
        if path:
            d, p = path_atoms(path)
            deny |= {a for a in d if a.lstrip("~") not in public or a in user}
            private |= p
    return deny, private


def default_allow() -> Allow:
    """Wordlist and builtins only, with the local user name and home folder denied."""
    deny, private = _local_denials()
    return Allow(deny=deny, private=private)


def _git_tracked(repo: Path) -> list[str]:
    if not (repo / ".git").exists():
        return []
    env = dict(os.environ)
    env["GIT_CEILING_DIRECTORIES"] = str(repo.parent)
    env.setdefault("GIT_CONFIG_PARAMETERS", "'safe.bareRepository=explicit' 'core.fsmonitor='")
    try:
        proc = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "ls-tree", "-r", "-z", "--name-only", "HEAD"],
            cwd=str(repo), stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
            errors="replace", timeout=GIT_TIMEOUT_SECS, env=env, shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    out = [p for p in proc.stdout.split("\0") if p and len(p) <= MAX_PATH_LEN and _SAFE_PATH.fullmatch(p) and ".." not in p]
    return out[:MAX_TRACKED]


def _source_names(repo: Path, tracked: list[str]) -> set:
    found: set = set()
    count = 0
    for rel in tracked:
        if count >= MAX_SOURCE_FILES or len(found) >= MAX_NAMES:
            break
        if not rel.endswith(".py"):
            continue
        path = repo / rel
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                source = fh.read(MAX_SOURCE_BYTES)
        except OSError:
            continue
        count += 1
        try:
            for tok in tokenize.generate_tokens(io.StringIO(source).readline):
                if tok.type == tokenize.NAME and _NAME.fullmatch(tok.string):
                    found.add(tok.string)
        except (tokenize.TokenError, SyntaxError, IndentationError, ValueError):
            continue
    return found


def build_allow(repo: object = None, private_paths=(), public_words=()) -> Allow:
    """The allowlist for one configured repository. A missing or unreadable repository gives the default.

    ``public_words`` (the configured label) are words the owner chose to publish: they are not denied
    even when a private path holds the same name, unless the name is also the user name."""
    names: set = set()
    paths: set = set()
    public: set = {w.lower() for w in public_words}
    for word in public_words:
        public.update(a for a in _ATOM_SPLIT.split(word.lower()) if a)
    if repo:
        root = Path(str(repo))
        tracked = _git_tracked(root)
        paths = set(tracked)
        for rel in tracked:
            for part in rel.lower().split("/"):
                public.add(part)
                public.update(a for a in _ATOM_SPLIT.split(part) if a)
        names = _source_names(root, tracked)
        for rel in tracked:
            base = rel.rsplit("/", 1)[-1]
            names.add(base)
            stem = base.rsplit(".", 1)[0]
            if _NAME.fullmatch(stem):
                names.add(stem)
    deny, private = _local_denials([repo, *private_paths] if repo else list(private_paths), public)
    return Allow(names=names, paths=paths, deny=deny, private=private)


def with_record_paths(allow: Allow, raw: object) -> Allow:
    """Deny the folder names and path strings the drill record itself lists as worktree paths."""
    if not isinstance(raw, dict):
        return allow
    value = raw.get("worktree_paths")
    items = list(value.values()) if isinstance(value, dict) else value if isinstance(value, list) else []
    deny: set = set()
    private: set = set()
    for item in items[:200]:
        if isinstance(item, str) and item:
            d, p = path_atoms(item[:512])
            deny |= d
            private |= p
    return allow.extended(deny, private) if (deny or private) else allow

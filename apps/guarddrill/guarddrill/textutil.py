"""Text and file helpers: wrap, sanitize, atomic write, containment check, safe removal."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import unicodedata
from pathlib import Path

WRAP_WIDTH = 100


def sanitize(text: str, keep_newlines: bool = True) -> str:
    """Replace control characters with ``?``. Newlines survive unless ``keep_newlines`` is False.

    Covers C0, DEL, C1 and every other character of Unicode category Cc, Cf, Cs, Co or Cn,
    plus the line and paragraph separators.
    """
    out: list[str] = []
    for ch in text:
        if ch == "\n" and keep_newlines:
            out.append(ch)
        elif unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn") or ch in "\u2028\u2029":
            out.append("?")
        else:
            out.append(ch)
    return "".join(out)


def wrap(text: str, width: int = WRAP_WIDTH) -> str:
    """Wrap ``text`` so that no line holds more than ``width`` characters.

    Breaks at spaces where possible; a word longer than ``width`` is cut hard.
    Existing line breaks are kept. Leading indentation of a line is repeated.
    """
    if width < 1:
        raise ValueError("width must be at least 1")
    lines_out: list[str] = []
    for line in text.split("\n"):
        stripped = line.lstrip(" ")
        indent = line[: len(line) - len(stripped)]
        if len(indent) >= width:
            indent = ""
        room = width - len(indent)
        current = ""
        for word in stripped.split(" "):
            while len(word) > room:
                if current:
                    lines_out.append(indent + current)
                    current = ""
                lines_out.append(indent + word[:room])
                word = word[room:]
            if not current:
                current = word
            elif len(current) + 1 + len(word) <= room:
                current += " " + word
            else:
                lines_out.append(indent + current)
                current = word
        lines_out.append(indent + current)
    return "\n".join(lines_out)


def atomic_write(path: Path | str, text: str) -> None:
    """Write ``text`` as UTF-8 (no BOM, LF kept as given) so a reader sees all or nothing."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def is_inside(path: Path | str, root: Path | str) -> bool:
    """True when ``path`` is ``root`` or lies below it, after resolving links and ``..``."""
    p = Path(os.path.realpath(path))
    r = Path(os.path.realpath(root))
    return p == r or r in p.parents


def check_output_path(out: Path | str, project: Path | str) -> None:
    """Raise ``ValueError`` naming both paths when ``out`` is the project or inside it."""
    if is_inside(out, project):
        raise ValueError(
            f"output folder {os.path.realpath(out)} is the project or lies inside the project "
            f"{os.path.realpath(project)}"
        )


def _make_writable(func, path, _exc_info) -> None:  # rmtree onerror hook
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        func(path)
    except OSError:
        pass


def remove_tree(path: Path | str, root: Path | str | None = None) -> bool:
    """Remove a folder tree without following symbolic links. Return True when it is gone.

    A link is unlinked, never entered. When ``root`` is given, a ``path`` that is not
    strictly below ``root`` is refused with ``ValueError``.
    """
    target = Path(path)
    if root is not None:
        r = Path(os.path.realpath(root))
        parent_real = Path(os.path.realpath(target.parent)) / target.name
        if r not in parent_real.parents:
            raise ValueError(f"refusing to remove {target}: not below {root}")
    if target.is_symlink() or (os.name == "nt" and _is_junction(target)):
        try:
            os.unlink(target)
        except OSError:
            try:
                os.rmdir(target)
            except OSError:
                pass
        return not os.path.lexists(target)
    if not target.exists():
        return True
    if target.is_file():
        try:
            os.chmod(target, stat.S_IWRITE)
            target.unlink()
        except OSError:
            pass
        return not target.exists()
    shutil.rmtree(target, onerror=_make_writable)
    return not target.exists()


def _is_junction(path: Path) -> bool:
    try:
        return bool(path.is_junction())
    except AttributeError:  # pragma: no cover
        return False

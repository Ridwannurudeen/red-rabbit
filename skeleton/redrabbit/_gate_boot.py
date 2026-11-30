"""The launcher of an unisolated gate run (fix round 1b of the Hardener port, Neon probe 17).

``python -P _gate_boot.py <pytest args>`` stands in for ``python -m pytest <args>`` in the gate's
unisolated branch, which the drill, replay, the planter's controls and guarddrill run against a
target tree. ``-P`` keeps the working directory (the tree) and this script's folder off
``sys.path`` at start-up. With the ``PYTHONPATH`` entries (the tree's import roots and whatever was
inherited) also taken off for a moment, this script imports pytest, pluggy, every default plugin
of ``_pytest``, Hypothesis's pytest plugin and the modules pytest and that plugin would otherwise
import later in the run (``_PINNED``: ``tomllib`` and ``packaging.version`` while pytest reads its
configuration, ``hypothesis``, ``colorama`` and ``pdb``; an optional one that is not installed is
blocked). They are then in ``sys.modules``, so no module of the tree with one of those names can
stand in for them, nor run before the import check that ``PYTEST_PLUGINS`` names is loaded. Then
``sys.path`` is what ``-m pytest`` gives (the working directory first) and pytest runs.

This is not a boundary: the tree's code still runs in this process, and ``sitecustomize`` or a
``.pth`` file still load at start-up. The isolated gate (design H14) is the boundary.
"""

import importlib
import os
import sys

# A missing required module ends the run with pytest's internal-error status, which the gate
# reads as did not run.
_FAILED = 3
_PINNED = (("tomllib", True), ("packaging", True), ("packaging.version", True),
           ("hypothesis", False), ("colorama", False), ("pdb", True))


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def main(argv: list[str]) -> int:
    start = list(sys.path)
    tree = {_key(p) for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p}
    sys.path[:] = [p for p in start if p and _key(p) not in tree]
    try:
        import pluggy  # noqa: F401  (pinned before the tree is on sys.path)
        import pytest
        from _pytest.config import default_plugins

        for name in default_plugins:
            importlib.import_module("_pytest." + name)
        try:
            import _hypothesis_pytestplugin  # noqa: F401
        except ImportError:
            pass
        for name, required in _PINNED:
            try:
                importlib.import_module(name)
            except ImportError:
                if required:
                    raise
                sys.modules[name] = None  # type: ignore[assignment]
    except ImportError as exc:
        sys.stderr.write(f"rr-gate-boot: {exc}\n")
        return _FAILED
    sys.path[:] = [os.getcwd(), *start]
    return int(pytest.main(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

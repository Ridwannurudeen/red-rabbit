"""Stand-ins for the MCP server tests. No test starts the real kiro-cli.

- kiro_standin_dir: a folder holding a fake `kiro-cli` (`kiro-cli.exe` on
  Windows, where a bare name starts only an .exe). Every launch appends one line to
  a marker file, so a test can assert that nothing was launched by checking that the
  marker is absent.
- write_slow_child: a script that prints on both streams, spawns a heartbeat
  grandchild that touches a marker file every 0.2 seconds, then sleeps. A test
  that ends the child tree checks that the heartbeat stops.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

HEARTBEAT_SECONDS = 0.2

_KIRO_BODY = '''\
import os, sys
with open({marker!r}, "a", encoding="utf-8") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\\n")
sys.stdout.write("kiro-cli stand-in\\n")
sys.stdout.flush()
os._exit(0)
'''

_HEARTBEAT_BODY = '''\
import os, sys, time
path = sys.argv[1]
while True:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(str(time.time()))
    time.sleep({interval})
'''

_SLOW_BODY = '''\
import subprocess, sys, time
heartbeat, grandchild = sys.argv[1], sys.argv[2]
subprocess.Popen([sys.executable, grandchild, heartbeat], stdin=subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
sys.stdout.write("slow child out\\n")
sys.stdout.flush()
sys.stderr.write("slow child err\\n")
sys.stderr.flush()
time.sleep({seconds})
'''


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def kiro_standin_dir(folder: Path, marker: Path) -> Path:
    """Create the stand-in `kiro-cli` in `folder` and return `folder`.

    Put `folder` alone on PATH to make the stand-in the kiro-cli that a Server
    child finds. The launch marker is `marker`; it appears on the first launch.
    """
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "kiro_standin.py"
    _write(script, _KIRO_BODY.format(marker=str(marker)))
    py = sys.executable
    if os.name == "nt":
        # A copy of the signed python.exe named kiro-cli.exe. Its kiro-cli._pth file
        # puts it in isolated mode with a site-packages of its own, where a .pth line
        # runs the script before the interpreter reads "chat" as a script name.
        base = Path(sys.base_prefix)
        shutil.copyfile(base / "python.exe", folder / "kiro-cli.exe")
        for dll in base.glob("*.dll"):
            shutil.copyfile(dll, folder / dll.name)
        zipped = base / f"python{sys.version_info[0]}{sys.version_info[1]}.zip"
        paths = [str(zipped), str(base / "DLLs"), str(base / "Lib"), "import site", ""]
        _write(folder / "kiro-cli._pth", "\n".join(paths))
        site_packages = folder / "Lib" / "site-packages"
        site_packages.mkdir(parents=True)
        run = f"import runpy, sys; sys.argv[:] = sys.orig_argv; runpy.run_path({str(script)!r})"
        _write(site_packages / "kiro_standin.pth", run + "\n")
    else:
        sh = folder / "kiro-cli"
        _write(sh, f'#!/bin/sh\nexec "{py}" "{script}" "$@"\n')
        sh.chmod(sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return folder


def path_with_only(folder: Path) -> str:
    """A PATH value that holds `folder` and nothing else."""
    return str(folder)


def write_slow_child(folder: Path, heartbeat: Path, seconds: float = 60.0) -> list[str]:
    """Create the slow child scripts and return its argument list."""
    folder.mkdir(parents=True, exist_ok=True)
    grandchild = folder / "heartbeat_grandchild.py"
    child = folder / "slow_child.py"
    _write(grandchild, _HEARTBEAT_BODY.format(interval=HEARTBEAT_SECONDS))
    _write(child, _SLOW_BODY.format(seconds=seconds))
    return [sys.executable, str(child), str(heartbeat), str(grandchild)]

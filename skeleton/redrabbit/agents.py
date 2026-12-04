"""Agent specs, per-worktree configs, launch arguments and the guarded run.

Every agent (planter, reviewer, hardener) has read tools, at most one
allow-only ``fs_write`` rule on its write root, and no shell. Configs and the
Kiro hook are written into the agent's own worktree and hidden through
``info/exclude``. :func:`guarded_run` is the one entry point that starts an
agent; nothing else launches ``kiro-cli``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Sequence

from redrabbit import _guard, containment, kirohook, live, procguard
from redrabbit.githooks import GUARD_PATH

AGENTS_DIR = ".kiro/agents"
TRUSTED_TOOLS = ("read_file",)
EXCLUDED_TOOLS = ("shell", "web", "subagent")
SHELL_DENY_RULE = {"capability": "shell", "match": ["*"], "effect": "deny"}
AGENT_PREFIX = "AGENT:"
DID_NOT_RUN = "DID_NOT_RUN"
RAN = "RAN"


def _closing(name: str) -> str:
    return (
        f'When you are done, print one final line that starts with "AGENT: {name}" '
        "followed by a one-line summary. Print nothing after it."
    )


@dataclass(frozen=True)
class AgentSpec:
    name: str
    tools: tuple[str, ...]
    trusted: tuple[str, ...]
    write_root: str | None
    prompt: str
    description: str = ""


def _check_write_root(write_root: str) -> str:
    """A relative POSIX path inside the worktree (Kiro matches rules relative to it)."""
    text = str(write_root).replace("\\", "/")
    absolute = text.startswith("/") or (len(text) > 1 and text[1] == ":")
    text = text.rstrip("/")
    pure = PurePosixPath(text)
    if (
        not text
        or absolute
        or any(part in ("..", ".", "") for part in pure.parts)
        or any(c in text for c in "*?[]\r\n")
    ):
        raise ValueError(f"write root must be a plain relative path inside the worktree: {write_root!r}")
    return pure.as_posix()


def PLANTER(package_path: str) -> AgentSpec:  # noqa: N802 - named as in the design
    name = "red-rabbit-planter"
    root = _check_write_root(package_path)
    return AgentSpec(
        name=name,
        tools=("read", "write"),
        trusted=TRUSTED_TOOLS,
        write_root=root,
        description="Plants one small candidate change aimed at an acceptance criterion.",
        prompt=(
            f"You plant exactly one small bug that breaks one acceptance criterion. "
            f"Edit files under {root}/ only. You have no shell. " + _closing(name)
        ),
    )


def REVIEWER() -> AgentSpec:  # noqa: N802
    name = "red-rabbit-reviewer"
    return AgentSpec(
        name=name,
        tools=("read",),
        trusted=TRUSTED_TOOLS,
        write_root=None,
        description="Reads a change and reports whether it breaks a promise.",
        prompt=(
            "You review the code in this worktree. You can read files only; you cannot "
            "write files or run commands. " + _closing(name)
        ),
    )


def HARDENER(tests_path: str) -> AgentSpec:  # noqa: N802
    name = "red-rabbit-hardener"
    root = _check_write_root(tests_path)
    return AgentSpec(
        name=name,
        tools=("read", "write"),
        trusted=TRUSTED_TOOLS,
        write_root=root,
        description="Adds tests that would catch the escaped rabbits.",
        prompt=(
            f"You add or strengthen tests. Edit files under {root}/ only. "
            "You have no shell. " + _closing(name)
        ),
    )


@dataclass(frozen=True)
class ExistingConfig:
    """A tracked agent config already in the worktree: its relative path and sha256."""

    relpath: str
    sha256: str


def user_spec(name: str) -> AgentSpec:
    """The spec for a user's own read-only reviewer agent (its config is not written)."""
    return AgentSpec(
        name=name,
        tools=("read",),
        trusted=TRUSTED_TOOLS,
        write_root=None,
        prompt="",
    )


def config_dict(spec: AgentSpec) -> dict:
    """The agent config. The shape is pinned by ``tests/fixtures/agent_config_shape.json``."""
    rules: list[dict] = []
    if spec.write_root is not None and "write" in spec.tools:
        rules.append(
            {"capability": "fs_write", "match": [f"{spec.write_root}/**"], "effect": "allow"}
        )
    rules.append(dict(SHELL_DENY_RULE, match=list(SHELL_DENY_RULE["match"])))
    return {
        "name": spec.name,
        "description": spec.description or spec.name,
        "prompt": spec.prompt,
        "tools": list(spec.tools),
        "excludedTools": list(EXCLUDED_TOOLS),
        "includeMcpJson": False,
        "permissions": {"rules": rules},
    }


def write_config(worktree: Path, spec: AgentSpec) -> Path:
    """Write ``<worktree>/.kiro/agents/<name>.json``; ``worktree`` must be an agent worktree."""
    worktree = Path(worktree)
    if not kirohook._is_agent_worktree(worktree):
        raise ValueError(f"not an agent worktree: {worktree}")
    path = worktree / AGENTS_DIR / f"{spec.name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(config_dict(spec), fh, indent=2)
        fh.write("\n")
    return path


ENGINE_FLAG = "--v3"
ENGINE = "v3"


def launch_args(
    spec: AgentSpec, task_prompt: str, kiro_cli: str | Sequence[str] = "kiro-cli"
) -> list[str]:
    """``[kiro-cli, chat, --v3, --no-interactive, --agent, <name>, --trust-tools=read_file, prompt]``.

    ``--v3`` selects Kiro's V3 engine: the V2 engine of kiro-cli 3.5 does not load
    project agents in headless mode.

    ``kiro_cli`` may be a list (an interpreter plus a script) so tests can use a
    stand-in; the agent arguments are the same either way.
    """
    prefix = [kiro_cli] if isinstance(kiro_cli, (str, os.PathLike)) else list(kiro_cli)
    trusted = ",".join(spec.trusted)
    if trusted != "read_file":
        raise ValueError(f"agents may trust read_file only, not {trusted!r}")
    return [
        *(str(p) for p in prefix),
        "chat",
        ENGINE_FLAG,
        "--no-interactive",
        "--agent",
        spec.name,
        f"--trust-tools={trusted}",
        task_prompt,
    ]


def parse_agent_line(output: str | None) -> str | None:
    """The last line that starts with ``AGENT:`` (case-sensitive), or ``None``."""
    found: str | None = None
    for line in (output or "").splitlines():
        text = line.strip()
        if text.startswith(AGENT_PREFIX):
            found = text
    return found


# ---------------------------------------------------------------------------
# guarded_run
# ---------------------------------------------------------------------------


@dataclass
class AgentRun:
    verdict: str  # RAN or DID_NOT_RUN
    entry: str
    reason: str = ""
    agent_line: str | None = None
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    launched: bool = False  # True once the agent process has started


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return _guard.run_git(args, str(cwd))


def _check_clean_tree(worktree: Path, base_commit: str) -> None:
    """The hardener starts only in a clean tree whose HEAD tree is the base commit's tree."""
    # Global ignore rules decide what counts as untracked, as for plain git.
    try:
        status = _guard.run_git(["status", "--porcelain"], str(worktree), protected=True,
                                timeout=_guard.STATUS_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"cannot read the status of {worktree}: {exc}") from exc
    if status.returncode != 0:
        raise ValueError(f"cannot read the status of {worktree}: {status.stderr.strip()}")
    inner = _guard.submodule_changes(str(worktree), timeout=_guard.STATUS_TIMEOUT_SECONDS)
    if inner is None:
        raise ValueError(f"cannot read the status inside the submodules of {worktree}")
    if status.stdout.strip() or inner:
        raise ValueError(
            f"the hardener needs a clean worktree with no patch applied; {worktree} has changes:\n"
            + (status.stdout.rstrip() + "".join(f"\n{code} {path}" for code, path in inner)).strip("\n")
        )
    head = _git(["rev-parse", "HEAD^{tree}"], worktree)
    base = _git(["rev-parse", f"{base_commit}^{{tree}}"], worktree)
    if head.returncode or base.returncode or head.stdout.strip() != base.stdout.strip():
        raise ValueError(
            f"the hardener needs a worktree at the base commit {base_commit}; {worktree} is not"
        )


_CREATE_NO_WINDOW = 0x08000000  # Windows only; read on win32 code paths only


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the agent and every process it started, then wait for the agent."""
    if sys.platform == "win32":
        # /T walks child processes (a venv launcher's interpreter, a CLI's tools).
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            shell=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_CREATE_NO_WINDOW,
        )
    else:
        import signal

        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _run_agent(args: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess:
    """Run the agent; on timeout kill its process tree, wait, and re-raise."""
    extra: dict = {}
    if sys.platform != "win32":
        extra["start_new_session"] = True  # own process group, so killpg reaches children
    else:
        extra["creationflags"] = _CREATE_NO_WINDOW  # stdio is piped, so no console is needed
    live.process_launching()
    popen_args, env, cgroup = live.launch(args, None)  # Linux: the run marker, and the run cgroup when delegated
    with subprocess.Popen(
        popen_args,
        cwd=str(cwd),
        env=env,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        **extra,
    ) as proc:
        try:
            if cgroup is not None:
                live.join_cgroup(proc.pid, cgroup)
            live.record_process(proc.pid, pgid=proc.pid if sys.platform != "win32" else None,
                                session=proc.pid if sys.platform != "win32" else None)
            live.process_launched()
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _kill_tree(proc)
            try:
                out, _err = proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                out = ""
            proc.wait()
            raise subprocess.TimeoutExpired(args, timeout, output=out) from exc
        except BaseException:
            _kill_tree(proc)
            raise
        return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)


def _run_agent_contained(args: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess:
    """Run the agent through ``procguard.run_contained``; a timeout raises ``TimeoutExpired``."""
    proc = procguard.run_contained(args, cwd, dict(os.environ), timeout)
    if proc is None:
        raise subprocess.TimeoutExpired(args, timeout, output="")
    if getattr(proc, "target_exec", True) is False:
        # The operating system never ran the agent: the exit status is the launcher's, not the
        # agent's. This is a refused start (an OSError, as on Windows), never a launched session.
        raise OSError(procguard.not_started_message(args, proc))
    return proc


def guarded_run(
    repo: Path,
    worktree: Path,
    spec: AgentSpec,
    task_prompt: str,
    timeout: float,
    *,
    kiro_cli: str | Sequence[str] = "kiro-cli",
    hook_python: Path | str = sys.executable,
    base_commit: str = "HEAD",
    existing_config: ExistingConfig | None = None,
    read_root: Path | str | None = None,
    contained: bool = True,
) -> AgentRun:
    """Run one agent inside the containment context (AC-42).

    Order: verify containment; (hardener) check the tree is clean; register
    ``agent-<name>-<run id>``; write config, Kiro hook and exclude patterns;
    preflight (must exit 2); delete the heartbeat; start the agent; in
    ``finally``, after the process has ended, unregister. A missing heartbeat
    or a missing ``AGENT:`` line gives ``DID_NOT_RUN``.
    """
    repo = Path(repo)
    worktree = Path(worktree)
    containment.verify(repo)
    if spec.name == "red-rabbit-hardener":
        _check_clean_tree(worktree, base_commit)

    run_id = uuid.uuid4().hex[:12]
    entry = f"agent-{spec.name}-{run_id}"
    scratch = Path(tempfile.mkdtemp(prefix="redrabbit-hb-"))
    heartbeat = scratch / "heartbeat"
    live.register(repo, entry, worktree)
    try:
        if existing_config is None:
            write_config(worktree, spec)
        write_root = worktree / spec.write_root if spec.write_root is not None else None
        hook_file = kirohook.write(
            worktree, hook_python, GUARD_PATH, live.live_dir(repo), heartbeat, write_root,
            read_root=read_root,
        )
        kirohook.exclude(worktree)
        with open(hook_file, encoding="utf-8") as fh:
            command = json.load(fh)["hooks"][0]["action"]["command"]
        if not kirohook.preflight(command, worktree, heartbeat):
            return AgentRun(DID_NOT_RUN, entry, reason="preflight probe did not exit 2")
        try:
            os.unlink(heartbeat)
        except FileNotFoundError:
            pass
        if existing_config is not None:
            try:
                actual = hashlib.sha256(
                    (worktree / existing_config.relpath).read_bytes()
                ).hexdigest()
            except OSError as exc:
                actual = f"unreadable ({exc.__class__.__name__})"
            if actual != existing_config.sha256:
                return AgentRun(
                    DID_NOT_RUN,
                    entry,
                    reason=(
                        f"agent config {existing_config.relpath} changed: expected sha256 "
                        f"{existing_config.sha256}, found {actual}"
                    ),
                )
        args = launch_args(spec, task_prompt, kiro_cli)
        try:
            if contained:
                proc = _run_agent_contained(args, worktree, timeout)
            else:
                proc = _run_agent(args, worktree, timeout)
        except procguard.ContainError as exc:
            return AgentRun(DID_NOT_RUN, entry, reason=str(exc))
        except subprocess.TimeoutExpired as exc:
            # _run_agent has killed the agent's whole process tree and waited for it.
            out = exc.stdout if isinstance(exc.stdout, str) else ""
            return AgentRun(
                DID_NOT_RUN, entry, reason=f"timed out after {timeout}s",
                stdout=out, launched=True,
            )
        line = parse_agent_line(proc.stdout)
        if not heartbeat.exists():
            return AgentRun(
                DID_NOT_RUN, entry, reason="the Kiro hook never fired (no heartbeat)",
                agent_line=line, exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr,
                launched=True,
            )
        if line is None:
            return AgentRun(
                DID_NOT_RUN, entry, reason="no AGENT: line in the output",
                exit_code=proc.returncode, stdout=proc.stdout, stderr=proc.stderr,
                launched=True,
            )
        return AgentRun(
            RAN, entry, agent_line=line, exit_code=proc.returncode,
            stdout=proc.stdout, stderr=proc.stderr, launched=True,
        )
    finally:
        live.unregister(repo, entry)
        shutil.rmtree(scratch, ignore_errors=True)

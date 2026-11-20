# skeleton

The reusable engine for Red Rabbit, published as the `redrabbit` package.

## Contents

- `redrabbit/` — library source
- `tests/` — engine tests (pytest + Hypothesis)
- `pyproject.toml` — package metadata and build config

## Rules

`redrabbit` has no dependencies beyond the standard library. It never imports from `apps/`.

## Containment

Containment keeps a planted bug (rabbit) from reaching a real branch, a ref or a configured remote. A human installs it. Replay and every drill refuse to start without a valid install.

### Layers

| Layer | Mechanism | What it stops |
|-------|-----------|---------------|
| No agent shell | Agent configs list no shell tool | An agent cannot run `git`, `rm` or `mv` at all |
| Kiro hook | `PreToolUse` hook (`kirohook.py`, `_guard.py` kiro mode): tool allowlist, writes confined to one root, fails closed | Non-allowlisted tools and writes outside the agent worktree |
| Git hooks | `pre-commit`, `pre-merge-commit`, `pre-applypatch`, `pre-push`, `reference-transaction` | Commit, merge, am, push and any ref update to a new commit while a rabbit is live |
| Headcount | `run_headcount` counts from the drill record, checks every ref, every worktree HEAD, the stash and a remote snapshot | Anything that slipped past the layers above; it fails the drill |

### Background rules

- **No agent shell.** Agents get no shell tool.
- **A missing list means refuse.** If the live list cannot be read, every layer acts as if a rabbit were live.
- **No layer parses shell commands.** Layers decide from the live list, the tool name, ref update values and a path check.
- **The headcount counts from the drill record,** never from the live list.
- **Containment is explicit.** Nothing installs it automatically.

### Threat model

| Actor | Can do | Stopped by |
|-------|--------|-----------|
| Agent (planter, reviewer, hardener) | Call Kiro tools | No shell, allowlisted tools, path-scoped writes, Kiro hook |
| Human at a terminal | Anything, including `--no-verify` | Not blocked; the headcount finds the result |
| Rabbit code run by the gate's `pytest` | Run any process as the user: `git commit`, `git push`, delete live entries, edit hooks, leave a detached child running | `reference-transaction` (not skipped by `--no-verify`), hardened gate environment, process container, remote snapshot, headcount |

**Guarantee: every local ref and the final state of every configured remote.** Two things cannot be detected locally:

- A push by URL to a remote that is not configured in the repository.
- Rabbit code that drops the hardened gate environment, pushes to a configured remote, and deletes what it pushed before the gate exits. The final `git ls-remote` then equals the one taken at the start. This is the same kind of limit as a push by URL: nothing local shows it, and a remote-side audit is impossible for remotes we do not control.

The hardened gate environment sets `GIT_ALLOW_PROTOCOL=none`, so `git` run from gate code with that environment refuses every fetch and push. Code that removes the variable first is not bound by it. Credentials usable without a prompt (an SSH agent, for example) and server-side enforcement are also outside what a local check controls.

**Gate processes.** Every gate command runs in a Windows Job Object (kill on close, no breakaway) or, on Linux, its own process group, and everything it started is killed before the gate returns. On Linux a child that calls `setsid` leaves the group and is not reached.

**Residual risk.** Kiro treats a hook that cannot start as no block. Three measures cover this: a preflight run before each agent starts, a heartbeat file the hook writes on every call, and the rule that agents have no shell.

### Install

Run these yourself. The engine never does.

```
python -m redrabbit containment install <repo>
python -m redrabbit containment uninstall <repo>
```

`install` writes the five git hooks into the repository's hooks folder and creates the live folder. It moves an existing user hook to `<name>.redrabbit-user`, and `uninstall` restores it. A relative `core.hooksPath` is refused.

### Live list recovery (human only)

```
python -m redrabbit live list <repo>
python -m redrabbit live remove <repo> <id>
```

`remove` refuses while the entry's worktree still exists or is listed by `git worktree list`, and refuses an unreadable entry. Agents have no shell, so only a human runs these.

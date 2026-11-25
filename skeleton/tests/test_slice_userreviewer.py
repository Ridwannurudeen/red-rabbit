"""Slice task 4.3: the user reviewer gate against the VERDICT_STANDIN stand-in.

Real temp repos and worktrees (system temp dir). No test starts kiro-cli.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import install_containment, make_repo, remove_tree
from _standins import VERDICT_STANDIN
from redrabbit import live
from redrabbit.gateapi import GateContext
from redrabbit.records import CodeRabbit
from redrabbit.userreviewer import MISSING_VERDICT, UserReviewerGate, load_user_reviewer
from redrabbit.worktree import WorktreeManager

NAME = "my-reviewer"
RELPATH = f".kiro/agents/{NAME}.json"
CONFIG_BYTES = (
    json.dumps(
        {
            "name": NAME,
            "tools": ["read"],
            "permissions": {
                "rules": [
                    {"capability": "fs_write", "match": ["**"], "effect": "deny"},
                    {"capability": "shell", "match": ["*"], "effect": "deny"},
                ]
            },
        },
        indent=2,
    )
    + "\n"
).encode("utf-8")

MODES = ["pass", "block", "garbled", "both-agree", "both-conflict", "no-agent-line", "no-hook"]
EXPECTED = {
    "pass": "ESCAPED",
    "block": "CAUGHT",
    "both-agree": "CAUGHT",
    "garbled": "DID_NOT_RUN",
    "both-conflict": "DID_NOT_RUN",
    "no-agent-line": "DID_NOT_RUN",
    "no-hook": "DID_NOT_RUN",
}


def _rabbit(n: int) -> CodeRabbit:
    return CodeRabbit(
        rabbit_id=f"r{n}",
        promise_id="p1",
        # The stand-in blocks pkg/mod.py:1, so the rabbit changes that line.
        patch=(
            "diff --git a/pkg/mod.py b/pkg/mod.py\n--- a/pkg/mod.py\n+++ b/pkg/mod.py\n"
            f"@@ -1 +1 @@\n-VALUE = 1\n+VALUE = {n + 2}\n"
        ),
        patch_id=f"PATCHID-{n}",
        claim=f"CLAIM-{n}",
        situation=f"SITUATION-{n}",
        status="planted",
    )


def _same(a: str, b: Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(str(b)))


# Feature: slice, Property 13: The user reviewer answers only on a valid verdict, one run per rabbit
@settings(max_examples=10, deadline=None)
@given(mode=st.sampled_from(MODES), count=st.integers(1, 4), mismatch=st.booleans())
def test_user_reviewer_answers_only_on_valid_verdict(mode, count, mismatch):
    """**Validates: Requirements 7.6, 7.7, 7.8, 7.9, 10.8, 10.9, 15.1, 15.2**"""
    scratch = Path(tempfile.mkdtemp(prefix="rr-test-ur-"))
    repo, sha = make_repo({"pkg/mod.py": "VALUE = 1\n", RELPATH: CONFIG_BYTES.decode("utf-8")})
    mgr = WorktreeManager()
    old_env = {k: os.environ.get(k) for k in ("RR_STANDIN_MODE", "RR_STANDIN_OUT")}
    worktree = None
    try:
        install_containment(repo)
        worktree = mgr.create(repo, sha)
        live.register(repo, "wt-user-review", worktree)
        standin = scratch / "verdict_standin.py"
        standin.write_text(VERDICT_STANDIN, encoding="utf-8")
        out = scratch / "out.jsonl"
        os.environ["RR_STANDIN_MODE"] = mode
        os.environ["RR_STANDIN_OUT"] = str(out)

        cfg = load_user_reviewer(repo, sha, Path(RELPATH))
        config_file = worktree / RELPATH
        if mismatch:
            with open(config_file, "wb") as fh:
                fh.write(CONFIG_BYTES + b"\n")
        before = config_file.read_bytes()

        context = GateContext(
            repo=repo,
            base_commit=sha,
            worktree=worktree,
            timeout=60.0,
            promise_texts={"p1": "PROMISE-ONE"},
            kiro_cli=[sys.executable, str(standin)],
        )
        rabbits = [_rabbit(n) for n in range(count)]
        answers = UserReviewerGate(cfg).run_group(context, rabbits)

        assert set(answers) == {r.rabbit_id for r in rabbits}
        assert config_file.read_bytes() == before  # never written by the gate

        launches = []
        if out.exists():
            with open(out, encoding="utf-8") as fh:
                launches = [json.loads(line) for line in fh if line.strip()]

        if mismatch:
            assert launches == []
            expected_sha = hashlib.sha256(CONFIG_BYTES).hexdigest()
            found_sha = hashlib.sha256(before).hexdigest()
            for a in answers.values():
                assert a.verdict == "DID_NOT_RUN"
                assert expected_sha in a.reason and found_sha in a.reason
            return

        assert len(launches) == count
        for rec, r in zip(launches, rabbits):
            argv = rec["argv"]
            assert argv[:6] == [
                "chat", "--v3", "--no-interactive", "--agent", NAME, "--trust-tools=read_file"
            ]
            assert len(argv) == 7 and r.rabbit_id in argv[6]
            assert _same(rec["cwd"], worktree)
            assert rec["status"] == ""
            assert any(_same(p, worktree) for p in rec["entries"].values())

        for r in rabbits:
            a = answers[r.rabbit_id]
            assert a.verdict == EXPECTED[mode]
            if a.verdict == "DID_NOT_RUN":
                assert a.reason
                if mode == "garbled":
                    assert a.reason == MISSING_VERDICT
                if mode == "both-conflict":
                    assert "conflicting verdicts" in a.reason
            else:
                assert a.detail["reply_form"]
                assert a.detail["reply_line"]
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if worktree is not None:
            mgr.remove(worktree)
        remove_tree(repo)
        remove_tree(scratch)

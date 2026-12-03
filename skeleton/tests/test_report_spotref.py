"""``--spot-ref``: a fresh clone that lacks the setup commit of a record still builds (task 8.2).

The self-drill records name a throwaway setup commit as their ``base_commit``. A public clone does
not hold it, so ``--spot`` would read nothing. ``--spot-ref`` names a commit that the clone does
hold. Real repositories under the system temp folder, repo-local identity, no network.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from _report_g3 import OPS_PATH, ops_text, spot_drill_dict, write_rabbit_folder
from _report_support import drill_record_bytes, make_repo, run_git, temp_folder
from redrabbit.report import cli


@pytest.fixture
def tmp():
    with temp_folder("rr-spotref-") as path:
        yield path


class CloneWorld:
    """Repository ``origin`` holds a pin commit and a setup commit; ``clone`` holds the pin only."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        origin_root = tmp / "origin"
        origin_root.mkdir()
        self.origin = make_repo(origin_root, {OPS_PATH: ops_text()})
        (self.origin.path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8", newline="\n")
        run_git(self.origin.path, "add", "-A")
        run_git(self.origin.path, "commit", "-q", "-m", "setup")
        self.setup_commit = run_git(self.origin.path, "rev-parse", "HEAD").stdout.strip()
        self.pin = self.origin.base_commit
        assert self.setup_commit != self.pin
        clone_root = tmp / "clone"
        clone_root.mkdir()
        self.clone = make_repo(clone_root, {OPS_PATH: ops_text()})  # same file bytes, other history
        self.pin_in_clone = self.clone.base_commit
        self.d = spot_drill_dict(self.setup_commit)  # the record names the setup commit
        self.record = tmp / "records" / "drill-record.json"
        self.record.parent.mkdir()
        self.record.write_bytes(drill_record_bytes(self.d))
        self.rabbits = write_rabbit_folder(tmp / "rabbits", self.d)
        self.out = tmp / "site"

    def argv(self, **override) -> list[str]:
        args = {"--out": self.out, "--drill": self.record, "--spot": self.record, "--rabbits": self.rabbits,
                "--repo": self.clone.path}
        args.update(override)
        return [str(x) for pair in args.items() for x in pair]


def test_the_clone_lacks_the_setup_commit(tmp):
    world = CloneWorld(tmp)
    with pytest.raises(subprocess.CalledProcessError):
        run_git(world.clone.path, "cat-file", "-t", world.setup_commit)
    assert run_git(world.clone.path, "cat-file", "-t", world.pin_in_clone).stdout.strip() == "commit"


def test_without_spot_ref_a_clone_without_the_setup_commit_is_refused(tmp, capsys):
    world = CloneWorld(tmp)
    assert cli.main(world.argv()) == 2
    assert not world.out.exists()
    assert "no round could be built" in capsys.readouterr().err


def test_with_spot_ref_the_clone_builds_and_a_second_run_checks_clean(tmp, capsys):
    world = CloneWorld(tmp)
    argv = world.argv(**{"--spot-ref": world.pin_in_clone})
    assert cli.main(argv) == 0
    capsys.readouterr()
    page = (world.out / "spot.html").read_text(encoding="utf-8")
    assert page.count('<section id="round-') == 2 and OPS_PATH in page
    assert cli.main([*argv, "--check"]) == 0


def test_spot_ref_must_be_a_full_commit_that_the_repository_holds(tmp, capsys):
    world = CloneWorld(tmp)
    for bad in ("HEAD", world.pin_in_clone[:12], world.pin_in_clone.upper()):
        assert cli.main(world.argv(**{"--spot-ref": bad})) == 2
        assert "--spot-ref is not a full lower-case commit id" in capsys.readouterr().err
    assert cli.main(world.argv(**{"--spot-ref": "1" * 40})) == 2
    assert "--spot-ref: the commit is not in --repo" in capsys.readouterr().err
    assert not world.out.exists()


def test_spot_ref_without_spot_is_refused(tmp, capsys):
    world = CloneWorld(tmp)
    code = cli.main(["--out", str(world.out), "--drill", str(world.record), "--spot-ref", world.pin_in_clone])
    assert code == 2 and "need --spot" in capsys.readouterr().err

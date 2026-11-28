"""Policy version and Landlock mode carried to the launcher."""

import json

import pytest

from guarddrill.census import policy


def test_policy_v2_carries_the_landlock_mode(tmp_path):
    for mode in ("required", "opt-out"):
        built = policy.build_policy(
            "C01", tmp_path / "work", tmp_path / "out", tmp_path / "repo", {},
            host_tmp=tmp_path / "host-tmp", import_root=tmp_path / "imports", landlock=mode)
        data = json.loads(built.to_json())
        assert data["version"] == 2 and data["landlock"] == mode
        assert policy.LaunchPolicy.from_json(built.to_json()) == built


@pytest.mark.parametrize("mode", ["", "maybe", "disabled", None, True])
def test_policy_rejects_an_unknown_landlock_mode(tmp_path, mode):
    built = policy.build_policy(
        "C01", tmp_path / "work", tmp_path / "out", tmp_path / "repo", {},
        host_tmp=tmp_path / "host-tmp", import_root=tmp_path / "imports")
    data = json.loads(built.to_json())
    data["landlock"] = mode
    with pytest.raises(policy.PolicyError, match="landlock mode"):
        policy.LaunchPolicy.from_json(json.dumps(data))
    with pytest.raises(policy.PolicyError, match="landlock mode"):
        policy.build_policy(
            "C01", tmp_path / "work", tmp_path / "out", tmp_path / "repo", {},
            host_tmp=tmp_path / "host-tmp", import_root=tmp_path / "imports", landlock=mode)

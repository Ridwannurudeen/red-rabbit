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


from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402


def _valid(tmp_path):
    return policy.build_policy(
        "C01", tmp_path / "work", tmp_path / "out", tmp_path / "repo", {},
        host_tmp=tmp_path / "host-tmp", import_root=tmp_path / "imports")


@settings(max_examples=25, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(key=st.text(min_size=1, max_size=8).filter(str.isidentifier),
       version=st.integers(min_value=-3, max_value=9).filter(lambda v: v != 2),
       mode=st.sampled_from(["", "maybe", "on", "off", "Required", "Opt-Out", "none"]))
def test_policy_codec_rejects_what_it_should(tmp_path, key, version, mode):
    # Property 12: the policy codec rejects an unknown key, a version other than 2 and a
    # landlock value other than the two, and a valid policy round-trips.
    built = _valid(tmp_path)
    assert policy.LaunchPolicy.from_json(built.to_json()) == built
    base = json.loads(built.to_json())
    if key not in base:
        bad = {**base, key: 1}
        with pytest.raises(policy.PolicyError):
            policy.LaunchPolicy.from_json(json.dumps(bad))
    with pytest.raises(policy.PolicyError):
        policy.LaunchPolicy.from_json(json.dumps({**base, "version": version}))
    if mode not in policy.LANDLOCK_MODES:
        with pytest.raises(policy.PolicyError):
            policy.LaunchPolicy.from_json(json.dumps({**base, "landlock": mode}))

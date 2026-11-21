"""Property test for the synthetic credentials (pure function, no git, no pytest subprocess)."""

from __future__ import annotations

import json
import os

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.credentials import NAMES, PREFIX, credential_env, value_of

# Environment-safe text: no NUL, no surrogates, no "=" issues for values.
_env_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    max_size=40,
)
_var_names = st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ_", min_size=1, max_size=12).map(
    lambda s: "RRGD_TEST_" + s
)
_prior = st.one_of(st.none(), _env_text)


class _Boom(Exception):
    pass


def _set(name: str, prior: str | None) -> None:
    if prior is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = prior


def _state(name: str) -> str | None:
    return os.environ.get(name)


# Feature: guard-drill, Property 20: Synthetic credentials are bounded and stable, and the environment is restored
# **Validates: Requirements 8.4, 8.5, 8.7, 14.11**
@settings(max_examples=100, deadline=None)
@given(name=st.sampled_from(NAMES))
def test_value_bounded_and_stable(name: str) -> None:
    v = value_of(name)
    assert 24 <= len(v) <= 256
    assert v == value_of(name)
    if name == "json_doc":
        # By design a JSON text cannot start with the prefix: the prefix sits in
        # the key and in the leaf of a nested object.
        assert not v.startswith(PREFIX)
        doc = json.loads(v)
        assert isinstance(doc, dict)
        (key, inner), = doc.items()
        assert key.startswith(PREFIX)
        assert isinstance(inner, dict)
        leaf = inner
        while isinstance(leaf, dict):
            (leaf,) = leaf.values()
        assert isinstance(leaf, str) and leaf.startswith(PREFIX)
    else:
        assert v.startswith(PREFIX)


# Feature: guard-drill, Property 20: Synthetic credentials are bounded and stable, and the environment is restored
# **Validates: Requirements 8.4, 8.5, 8.7, 14.11**
@settings(max_examples=100, deadline=None)
@given(
    names=st.lists(_var_names, min_size=1, max_size=4),
    priors=st.lists(_prior, min_size=4, max_size=4),
    raise_inside=st.booleans(),
)
def test_environment_restored(names: list[str], priors: list[str | None], raise_inside: bool) -> None:
    uniq = list(dict.fromkeys(names))
    before = {n: priors[i] for i, n in enumerate(uniq)}
    try:
        for n, p in before.items():
            _set(n, p)
        try:
            with credential_env(names):
                for n in uniq:
                    assert _state(n) is not None
                    assert _state(n).startswith(PREFIX)
                if raise_inside:
                    raise _Boom()
        except _Boom:
            assert raise_inside
        else:
            assert not raise_inside
        for n, p in before.items():
            assert _state(n) == p
    finally:
        for n in uniq:
            os.environ.pop(n, None)


def test_unknown_name_rejected() -> None:
    with pytest.raises(ValueError):
        value_of("nope")

"""The Validator (task 2.2; requirements 1, 2 and 3): every rejection path, and the span replacement."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit import livespan

from livedrill import config
from livedrill.validator import Rejected, validate


def body(promise: object = "AC-2", source: object = "", **extra: object) -> bytes:
    return json.dumps({"promise": promise, "source": source, **extra}).encode("utf-8")


def pad(source: str, text: str) -> str:
    """``text`` inserted after the first line (the def line), so it stays inside the function."""
    head, rest = source.split("\n", 1)
    return head + "\n" + text + rest


def good(pin, promise: str = "AC-2") -> str:

    return pin.function_texts[pin.functions[promise]]


def reject(pin, raw: bytes, status: int, code: str) -> Rejected:
    with pytest.raises(Rejected) as info:
        validate(raw, pin)
    assert (info.value.status, info.value.code) == (status, code)
    assert info.value.message == config.MESSAGES[code]
    return info.value


# --- the accepted path ----------------------------------------------------------------------

def test_the_pinned_function_is_accepted_and_changes_nothing(pin) -> None:
    for promise, name in pin.functions.items():
        request = validate(body(promise, good(pin, promise)), pin)
        assert request.function == name
        assert request.parser_text == pin.parser_text
        assert not hasattr(request, "diff")  # the service builds no diff (fix round R1, item 2)


def test_an_edit_changes_only_the_span(pin) -> None:
    source = good(pin).replace("return label or number", "return number")
    request = validate(body("AC-2", source), pin)
    before, after = livespan.split_lines(pin.parser_text), livespan.split_lines(request.parser_text)
    span = livespan.top_level_function(pin.parser_text, "_legacy_id")
    assert before[:span.start - 1] == after[:span.start - 1]
    assert before[span.end:] == after[span.end - (len(before) - len(after)):]
    assert request.parser_text.count("return number") == pin.parser_text.count("return number") + 1
    assert request.source_bytes == len(source.encode("utf-8"))


@pytest.mark.parametrize("promise", config.PROMISES)
def test_each_recorded_rabbit_is_accepted_as_an_edit(pin, ctx_dir, promise: str) -> None:
    request = validate(body(promise, pin.recorded[promise]), pin)
    manifest = json.loads((ctx_dir / "diffs" / "rabbits.json").read_text(encoding="utf-8"))
    diff = next(e["diff"] for e in manifest["rabbits"] if e["criterion"] == promise)
    patched = livespan.apply_unified_diff(pin.parser_text, (ctx_dir / "diffs" / diff).read_text(encoding="utf-8"))
    assert request.parser_text == patched


def test_crlf_and_trailing_blank_lines_are_normalised(pin) -> None:
    source = good(pin).replace("\n", "\r\n") + "\r\n\r\n"
    assert validate(body("AC-2", source), pin).parser_text == pin.parser_text


def test_comments_outside_the_function_are_refused_but_inside_are_fine(pin) -> None:
    reject(pin, body("AC-2", "# a note\n" + good(pin)), 400, "bad_file")
    reject(pin, body("AC-2", good(pin) + "# another\n"), 400, "bad_file")
    assert validate(body("AC-2", pad(good(pin), "    # a note\n")), pin).function == "_legacy_id"

# --- the body --------------------------------------------------------------------------------

def test_a_body_over_16384_bytes_is_413(pin) -> None:
    reject(pin, b" " * (config.MAX_BODY_BYTES + 1), 413, "too_large")
    reject(pin, body("AC-2", "x" * 20000), 413, "too_large")


def test_a_body_of_exactly_16384_bytes_is_judged_on_its_content(pin) -> None:
    raw = (body("AC-2", good(pin)) + b" " * config.MAX_BODY_BYTES)[:config.MAX_BODY_BYTES]
    assert len(validate(raw, pin).parser_text) > 0


@pytest.mark.parametrize("raw", [
    b"", b"not json", b"\xff\xfe\x00", b"[]", b"null", b"1", b'"AC-1"', b"{}",
    b'{"promise": "AC-2"}', b'{"source": "x"}',
    b'{"promise": "AC-2", "source": "x", "path": "../x"}',
    b'{"promise": "AC-2", "promise": "AC-1", "source": "x"}',
    b'{"promise": 2, "source": "x"}', b'{"promise": "AC-2", "source": 7}',
    b'{"promise": null, "source": null}', b'{"promise": ["AC-2"], "source": "x"}',
    b'{"promise": "AC-2", "source": {"a": 1}}',
    b"[" * 16000, b'{"promise": ' + b"[" * 16000,
    b'{"promise": "AC-2", "source": "x"} trailing', b"\xef\xbb\xbf{}",
])
def test_a_body_that_is_not_the_two_keys_is_400(pin, raw: bytes) -> None:
    reject(pin, raw, 400, "bad_json")


@pytest.mark.parametrize("promise", ["", "AC-5", "AC-8", "ac-1", "AC-1 ", "AC-01", "AC-1\n", "../etc/passwd", "AC-1;rm"])
def test_a_promise_outside_the_six_is_400(pin, promise: str) -> None:
    reject(pin, body(promise, good(pin)), 400, "bad_promise")


# --- the source text -------------------------------------------------------------------------

def test_a_source_over_8192_bytes_is_refused(pin) -> None:
    padded = pad(good(pin), "    # " + "x" * config.MAX_SOURCE_BYTES + "\n")
    reject(pin, body("AC-2", padded), 400, "bad_source")


def test_a_source_of_exactly_8192_bytes_is_accepted(pin) -> None:
    text = good(pin)
    room = config.MAX_SOURCE_BYTES - len(text.encode("utf-8")) - len("    #\n")
    source = pad(text, "    #" + "x" * room + "\n")
    assert len(source.encode("utf-8")) == config.MAX_SOURCE_BYTES
    assert validate(body("AC-2", source), pin).function == "_legacy_id"
    reject(pin, body("AC-2", pad(source, "y")), 400, "bad_source")


def test_a_source_with_more_than_200_lines_is_refused(pin) -> None:
    many = pad(good(pin), "    #\n" * 200)
    reject(pin, body("AC-2", many), 400, "bad_source")
    ok = pad(good(pin), "    #\n" * (200 - len(livespan.split_lines(good(pin)))))
    assert len(livespan.split_lines(ok)) == 200
    assert validate(body("AC-2", ok), pin).function == "_legacy_id"


@pytest.mark.parametrize("source", ["", "   \n\n", "\n"])
def test_an_empty_source_is_refused(pin, source: str) -> None:
    reject(pin, body("AC-2", source), 400, "bad_source")


def test_a_nul_byte_is_refused(pin) -> None:
    reject(pin, body("AC-2", good(pin).replace("return", "ret\x00urn")), 400, "bad_source")
    reject(pin, b'{"promise": "AC-2", "source": "def f():\\u0000 pass"}', 400, "bad_source")


def test_a_lone_surrogate_is_not_valid_utf8(pin) -> None:
    reject(pin, b'{"promise": "AC-2", "source": "def _legacy_id(label, number):\\n    return \\ud800"}', 400, "bad_source")


def test_invalid_utf8_bytes_in_the_body_are_refused(pin) -> None:
    raw = b'{"promise": "AC-2", "source": "def _legacy_id():\\n    return \xc3\x28"}'
    reject(pin, raw, 400, "bad_json")


# --- exactly one function ---------------------------------------------------------------------

def test_two_functions_are_refused(pin) -> None:
    reject(pin, body("AC-2", good(pin) + "\n\ndef other():\n    pass\n"), 400, "bad_function")


def test_an_import_at_module_level_is_refused(pin) -> None:
    reject(pin, body("AC-2", "import os\n" + good(pin)), 400, "bad_function")
    reject(pin, body("AC-2", good(pin) + "\nimport os\n"), 400, "bad_function")
    reject(pin, body("AC-2", "from os import system\n" + good(pin)), 400, "bad_function")


@pytest.mark.parametrize("extra", ["x = 1\n", "print('hi')\n", "__import__('os').system('id')\n", "if True:\n    pass\n",
                                   "class C:\n    pass\n", "lambda: 0\n", "with open('x') as f:\n    pass\n"])
def test_any_other_statement_at_module_level_is_refused(pin, extra: str) -> None:
    reject(pin, body("AC-2", extra + good(pin)), 400, "bad_function")
    reject(pin, body("AC-2", good(pin) + extra), 400, "bad_function")


@pytest.mark.parametrize("source", [
    "x = 1\n", "class _legacy_id:\n    pass\n", "_legacy_id = lambda label, number: 1\n", "pass\n",
    "async def _legacy_id(label: str | None, number: str) -> str:\n    return number\n",
    "@staticmethod\ndef _legacy_id(label: str | None, number: str) -> str:\n    return number\n",
    "def _legacy_id(label: str | None, number: str) -> str:\n    return number\n)\n",
    "def _legacy_id(:\n", "  def _legacy_id(label: str | None, number: str) -> str:\n    return number\n",
    "(" * 500, "def _legacy_id(label: str | None, number: str) -> str:\n    return " + "(" * 400 + ")" * 400 + "\n",
])
def test_a_non_function_or_unparsable_text_is_refused(pin, source: str) -> None:
    reject(pin, body("AC-2", source), 400, "bad_function")


# --- the name and the signature ---------------------------------------------------------------

@pytest.mark.parametrize("source", [
    "def other(label: str | None, number: str) -> str:\n    return number\n",
    "def _legacy_id(lbl: str | None, number: str) -> str:\n    return number\n",
    "def _legacy_id(label: str | None, number: str, extra: int = 0) -> str:\n    return number\n",
    "def _legacy_id(label: str | None) -> str:\n    return label\n",
    "def _legacy_id(label: str, number: str) -> str:\n    return number\n",
    "def _legacy_id(label: str | None, number: str) -> int:\n    return 1\n",
    "def _legacy_id(label: str | None, number: str):\n    return number\n",
    "def _legacy_id(label, number):\n    return number\n",
    "def _legacy_id(label: str | None, number: str = '1') -> str:\n    return number\n",
    "def _legacy_id(label: str | None, /, number: str) -> str:\n    return number\n",
    "def _legacy_id(label: str | None, *, number: str) -> str:\n    return number\n",
    "def _legacy_id(*label: str, number: str) -> str:\n    return number\n",
    "def _legacy_id[T](label: str | None, number: str) -> str:\n    return number\n",  # a generic version
])
def test_a_changed_name_or_signature_is_refused(pin, source: str) -> None:
    reject(pin, body("AC-2", source), 400, "bad_signature")


def test_a_generic_version_of_the_pinned_function_is_bad_signature_but_a_body_edit_is_fine(pin) -> None:
    pinned = good(pin)
    generic = pinned.replace("def _legacy_id(", "def _legacy_id[T](", 1)
    assert generic != pinned
    reject(pin, body("AC-2", generic), 400, "bad_signature")
    assert validate(body("AC-2", pinned.replace("return label or number", "return number")), pin).function == "_legacy_id"


def test_a_function_of_another_promise_is_refused(pin) -> None:
    reject(pin, body("AC-2", good(pin, "AC-7")), 400, "bad_signature")
    reject(pin, body("AC-7", good(pin, "AC-2")), 400, "bad_signature")


def test_a_promise_that_shares_a_function_accepts_the_same_text(pin) -> None:
    for promise in ("AC-1", "AC-3", "AC-4", "AC-6"):
        assert validate(body(promise, good(pin, promise)), pin).function == "_scan"


def test_the_body_of_the_function_may_import_and_do_anything_syntactic(pin) -> None:
    source = "def _legacy_id(label: str | None, number: str) -> str:\n    import os\n    return os.sep or number\n"
    assert validate(body("AC-2", source), pin).function == "_legacy_id"


# --- fixed messages ----------------------------------------------------------------------------

def test_no_message_repeats_any_part_of_the_request(pin) -> None:
    secret = "SECRETMARK-91f2"
    cases = [
        body(secret, good(pin)),
        body("AC-2", f"def {secret}():\n    pass\n"),
        body("AC-2", f"{secret} = 1\n"),
        body("AC-2", f"def _legacy_id({secret}, number):\n    pass\n"),
        body("AC-2", f"def _legacy_id(:{secret}\n"),
        f'{{"{secret}": 1}}'.encode(),
        f"{secret}".encode(),
    ]
    for raw in cases:
        with pytest.raises(Rejected) as info:
            validate(raw, pin)
        assert secret not in info.value.message and secret not in str(info.value) and secret not in repr(info.value)
        assert info.value.message in config.MESSAGES.values()


def test_every_message_is_a_constant_of_the_configuration() -> None:
    for code, message in config.MESSAGES.items():
        assert isinstance(message, str) and message and "{" not in message, code


@settings(max_examples=60, deadline=None)
@given(st.binary(max_size=300))
def test_property_random_bytes_only_ever_give_a_rejection(pin, raw: bytes) -> None:
    try:
        validate(raw, pin)
    except Rejected as exc:
        assert exc.message in config.MESSAGES.values()


@settings(max_examples=60, deadline=None)
@given(st.text(max_size=400))
def test_property_random_source_only_ever_gives_a_request_or_a_rejection(pin, source: str) -> None:
    try:
        request = validate(json.dumps({"promise": "AC-2", "source": source}).encode("utf-8"), pin)
    except Rejected as exc:
        assert exc.message in config.MESSAGES.values()
    else:
        assert request.function == "_legacy_id"
        assert livespan.changed_function(pin.parser_text, request.parser_text) == "_legacy_id" \
            or request.parser_text == pin.parser_text


def test_a_canary_as_a_trailing_comment_on_the_last_line_is_accepted(pin) -> None:
    source = good(pin).rstrip("\n") + "  # canary-0123456789\n"
    request = validate(body("AC-2", source), pin)
    assert request.function == "_legacy_id"
    assert "# canary-0123456789" in request.parser_text


def test_a_comment_line_after_the_function_is_refused(pin) -> None:
    source = good(pin) + "# canary-0123456789"
    reject(pin, body("AC-2", source), 400, "bad_file")

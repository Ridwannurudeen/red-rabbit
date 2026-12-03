"""Round-five checks against the independent verifier, with no scrubber calls."""

import pytest

from graveyard_shift.allow import Allow
from graveyard_shift.verify import check_id, check_text


@pytest.mark.parametrize("kind,headers,tail,separator,closed", [
    ("RSA PRIVATE KEY", ["Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,ABCD"], "aB12", "\n", True),
    ("PGP PRIVATE KEY BLOCK", ["Version: test", "Comment: test"], "Zz9Q", " ", True),
    ("PGP MESSAGE", ["Version: test"], "eF34", "\r\n", False),
])
def test_armor_and_its_previously_published_tail(kind, headers, tail, separator, closed):
    armor = [f"-----BEGIN {kind}-----", *headers, "", "MIIEowIBAAKCAQEA", tail]
    if closed:
        armor.append(f"-----END {kind}-----")
    assert "secret" in check_text(separator.join(armor), Allow())
    # A broken producer can strip both delimiters and leave only generated marks and a body fragment.
    rendered = ["[secret]", "[x]", tail]
    if closed:
        rendered.append("[secret]")
    assert check_text(separator.replace("\r\n", "\n").join(rendered), Allow())


@pytest.mark.parametrize("text,kind", [
    ("qzx-vbn-wrt-plk-mnb", "word"),
    ("qz-vb-wr", "word"),
    ("Long, Mark", "private"),
    ("MARK LONG", "private"),
    ("Mark (Long)", "private"),
    ("home/mark/docs", "path"),
    ("555-867-5309", "private"),
    ("4111 1111 1111 1111", "private"),
    ("pass : correct valid blue", "secret"),
])
def test_verifier_refuses_private_forms(text, kind):
    assert kind in check_text(text, Allow(), claim=True)


def test_verifier_preserves_words_before_colons():
    assert check_text("line: returns", Allow(), claim=True) == []


@pytest.mark.parametrize("bullet", [
    '- sc-rabbit-1 (AC-1) got past examples, full. "line"',
    '- full caught sc-rabbit-1 (AC-1) last night and now says escaped. "line"',
    '- full now catches sc-rabbit-1 (AC-1); last night: escaped.',
])
def test_generated_rabbit_ids_are_permitted_only_as_metadata(bullet):
    header = "# Graveyard Shift: example, unknown time\n"
    assert check_text(header + bullet, Allow()) == []
    assert check_id("sc-rabbit-1", Allow())
    for deny in ("sc", "~rabbit", "sc-rabbit-1"):
        assert not check_id("sc-rabbit-1", Allow(deny={deny}))
        assert check_text(header + bullet, Allow(deny={deny}))
    assert check_text(header + 'before sc-rabbit-1', Allow())
    assert check_text(header + '- r1 (AC-1) got past full. "sc-rabbit-1"', Allow())

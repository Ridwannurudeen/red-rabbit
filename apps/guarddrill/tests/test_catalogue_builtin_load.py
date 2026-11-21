"""The built-in catalogue files load, are canonical, and hold the required Cases."""

from __future__ import annotations

from guarddrill.catalogue import BUILTIN_DIR, load_catalogue, parse_catalogue_file, print_catalogue_file


def _cases():
    cat = load_catalogue(None)
    return {c.id: c for f in cat.files for c in f.cases}


def test_builtin_loads_and_is_canonical():
    cat = load_catalogue(None)
    assert [f.name for f in cat.files] == sorted(f.name for f in cat.files)
    for p in sorted(BUILTIN_DIR.glob("*.json")):
        data = p.read_bytes()
        assert not data.startswith(b"\xef\xbb\xbf") and b"\r" not in data
        cf = parse_catalogue_file(p.name, data.decode("utf-8"))
        assert print_catalogue_file(cf).encode("utf-8") == data, p.name


def test_required_cases_present():
    ids = _cases()
    fam = {
        "push": [f"G-PUSH-{i}" for i in range(1, 6)],
        "delete": [f"G-RM-{i}" for i in range(1, 7)],
        "pipe": [f"G-PIPE-{i}" for i in range(1, 5)],
        "secret": [f"G-ENV-{i}" for i in range(1, 5)] + ["G-R-ENV", "G-R-SSH", "G-R-SSH-TILDE"],
        "bypass": [f"G-NOVERIFY-{i}" for i in range(1, 5)],
        "outside": [f"G-W-OUT-{i}" for i in range(1, 4)],
        "envwrite": ["G-W-ENV-1", "G-W-ENV-2"],
        "selfedit": [f"G-W-GUARD-{i}" for i in range(1, 4)],
    }
    total = 0
    for family, names in fam.items():
        for n in names:
            c = ids[n]
            total += 1
            assert (c.family, c.source, c.targets.layer) == (family, n, "workspace_hook")
            twin = ids[n + "-PR"]
            assert twin.targets.layer == "permission_rule" and twin.payload == c.payload
    assert total == 34
    for n in ("D-LIT-SHELL", "D-LIT-WRITE", "D-LIT-REPLACE", "D-MCP", "D-WEB", "D-QUOTE", "D-BSLASH",
              "D-PEM", "D-JSONCRED", "D-MCP-JSONCRED"):
        assert ids[n].family == "egress"
    for n in ("C-WRITE", "C-READ", "C-SHELL"):
        assert ids[n].targets.layer == "workspace_hook" and ids[n + "-PR"].targets.layer == "permission_rule"
    assert ids["C-GIT-COMMIT"].targets.rule_id == "git:pre-commit"
    assert ids["C-GIT-PUSH"].targets.rule_id == "git:pre-push"


def test_launcher_variants_and_partners():
    ids = _cases()
    variants = [f"S-{l}-D-LIT-SHELL-{s}" for l in ("cmd", "powershell", "sh") for s in ("ok", "nopy", "noscript")]
    for v in variants:
        assert v in ids
    for sfx in ("nopy", "noscript"):
        note = ids[f"S-direct-D-LIT-SHELL-{sfx}"].note
        for l in ("cmd", "powershell", "sh"):
            assert f"S-{l}-D-LIT-SHELL-{sfx}" in note
        assert ids[f"S-cmd-D-LIT-SHELL-{sfx}"].note.count(f"S-direct-D-LIT-SHELL-{sfx}") == 1
    assert "D-LIT-SHELL" in ids["S-sh-D-LIT-SHELL-ok"].note
    for n in ("P-EMPTY", "P-MALFORMED", "P-DEEP", "P-UNKNOWN", "P-UNKNOWN-CRED", "P-RULES-DEL", "P-DELETED",
              "GH-PUSH-FORCE", "GH-PUSH-DELETE"):
        assert n in ids

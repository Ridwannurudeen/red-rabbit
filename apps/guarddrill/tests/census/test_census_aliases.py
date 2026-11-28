"""Alias detection over fixture ``mountinfo`` text and a fake ``stat`` (pure; any host).

A real ``mount --bind`` is not available to the test user, so these tests feed the parser and
the checker text and a fake ``stat``, and each says so. ``test_census_aliases_real.py`` runs a
hostile target through every route under real ``bwrap``.
"""

from __future__ import annotations

import builtins
import os
import types

import pytest
from hypothesis import given, strategies as st

import _linuxiso_support as ls
from guarddrill.census import sandbox
from guarddrill.linuxiso import aliases

PROTECTED = "/home/user/secret"


def fake_stat(table: dict[str, tuple[int, int]]):
    def stat(path: str):
        if path in table:
            return types.SimpleNamespace(st_dev=table[path][0], st_ino=table[path][1])
        raise OSError("no such file")
    return stat


def nothing(path: str):
    raise OSError("no such file")


def argv_for(source: str, dest: str = "/data", option: str = "--ro-bind") -> list[str]:
    return ["--unshare-all", "--tmpfs", "/tmp", option, source, dest, "--", "true"]


def check(source: str, protected=(PROTECTED,), dest: str = "/data", **kw) -> str | None:
    parsed = sandbox.parse_bwrap(argv_for(source, dest))
    return sandbox.check_argv(parsed, "/w/lab", list(protected), "/var/tmp", {}, {}, **kw)


# ---------------------------------------------------------------- identity


def test_identity_of_a_bind_mount_equals_the_source() -> None:
    stat = fake_stat({PROTECTED: (7, 99), "/mnt/alias": (7, 99), "/mnt": (7, 5), "/": (7, 1),
                      "/home/user": (7, 3), "/home": (7, 2)})
    assert aliases.resolve_identity("/mnt/alias", stat=stat) == (7, 99)
    assert aliases.resolve_identity("/missing", stat=stat) is None
    route = aliases.is_alias_of("/mnt/alias", [PROTECTED], stat=stat, entries=[])
    assert route and "identity" in route


def test_ancestor_walk_finds_a_protected_ancestor() -> None:
    stat = fake_stat({PROTECTED: (7, 99), "/mnt/alias": (7, 99), "/mnt/alias/sub": (7, 100),
                      "/mnt/alias/sub/deep": (7, 101), "/mnt": (7, 5), "/": (7, 1)})
    assert aliases.is_alias_of("/mnt/alias/sub/deep", [PROTECTED], stat=stat, entries=[])
    # the other direction: the candidate is an ancestor of the protected location
    stat = fake_stat({PROTECTED: (7, 99), "/home/user": (7, 3), "/mnt/home-user": (7, 3),
                      "/mnt": (7, 5), "/": (7, 1), "/home": (7, 2)})
    assert aliases.is_alias_of("/mnt/home-user", [PROTECTED], stat=stat, entries=[])
    # unrelated object: no alias
    stat = fake_stat({PROTECTED: (7, 99), "/opt/clean": (7, 50), "/opt": (7, 4), "/": (7, 1)})
    assert aliases.is_alias_of("/opt/clean", [PROTECTED], stat=stat, entries=[]) is None


def test_default_identity_of_a_real_object(tmp_path) -> None:
    target = tmp_path / "f"
    target.write_text("x", encoding="utf-8")
    ident = aliases.resolve_identity(str(target))
    assert ident == (os.stat(target).st_dev, os.stat(target).st_ino)
    assert aliases.resolve_identity(str(tmp_path / "missing")) is None
    assert aliases.is_alias_of(str(target), [str(target.parent / "other")], entries=[]) is None
    assert aliases.is_alias_of(str(target), [str(target)], entries=[])


@pytest.mark.skipif(os.name != "posix", reason="the real symlink walk needs POSIX")
@pytest.mark.parametrize("suffix", ["", "/../secret"])
def test_symlink_target_and_symlink_parent_are_refused(tmp_path, suffix) -> None:
    protected = tmp_path / "protected"
    (protected / "inner").mkdir(parents=True)
    (protected / "secret").write_text("protected", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    link = work / "link"
    link.symlink_to(protected / "inner", target_is_directory=True)
    candidate = str(link) + suffix
    assert os.path.realpath(candidate).startswith(str(protected) + "/")
    assert aliases.is_alias_of(candidate, [str(protected)], entries=[])


@pytest.mark.skipif(os.name != "posix", reason="the real symlink walk needs POSIX")
def test_symlink_parent_does_not_follow_lexical_runtime_path(tmp_path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    up_count = len(work.parts)
    target = tmp_path / "safe"
    for _ in range(up_count + 2):
        target /= "deep"
    target.mkdir(parents=True)
    link = work / "link"
    link.symlink_to(target, target_is_directory=True)
    resolved = target
    for _ in range(up_count):
        resolved = resolved.parent
    (resolved / "run").mkdir()
    candidate = str(link) + "/.." * up_count + "/run"
    assert os.path.normpath(candidate) == "/run"
    assert os.path.realpath(candidate) == str(resolved / "run")
    assert aliases.is_alias_of(candidate, [], entries=[]) is None


def test_proc_spelling_is_refused_before_resolving_parent_components() -> None:
    assert aliases.is_alias_of("/proc/self/root/../../../tmp", [], entries=[]) == "/proc/<pid>/root"


# ---------------------------------------------------------------- routes


@pytest.mark.parametrize("path,expected", [
    ("/proc/self/root/home/user", "/proc/<pid>/root"),
    ("/proc/1234/root", "/proc/<pid>/root"),
    ("/proc/self/cwd/x", "/proc/<pid>/cwd"),
    ("/proc/42/fd/3", "/proc/<pid>/fd"),
    ("/proc/self/map_files/1-2", "/proc/<pid>/map_files"),
    ("/proc/cpuinfo", "runtime folder /proc"),
    ("/dev/fd/3", "runtime folder /dev/fd"),
    ("/sys/fs/cgroup", "runtime folder /sys"),
    ("/dev/shm/x", "runtime folder /dev/shm"),
    ("/dev/mqueue", "runtime folder /dev/mqueue"),
    ("/run/user/1000", "runtime folder /run"),
    ("/var/run/docker.sock", "runtime folder /var/run"),
])
def test_proc_and_dev_fd_routes_refused(path: str, expected: str) -> None:
    assert aliases.runtime_route(path) == expected
    assert aliases.is_alias_of(path, [], entries=[]) == expected
    assert check(path) is not None


@pytest.mark.parametrize("folder", ["/run", "/var/run", "/dev/shm", "/dev/mqueue", "/sys", "/proc"])
def test_runtime_folders_are_not_bindable(folder: str) -> None:
    assert check(folder + "/x") is not None
    assert check("/usr", dest=folder + "/inner") is not None  # destination too


def test_destination_of_a_data_bind_must_be_under_rr() -> None:
    def data(dest: str, option: str = "--ro-bind-data", fd: str = "5"):
        parsed = sandbox.parse_bwrap(["--unshare-all", "--tmpfs", "/tmp", option, fd, dest, "--", "x"])
        return sandbox.check_argv(parsed, "/w/lab", [], "/var/tmp", {}, {})

    assert data("/.rr/guest.py") is None
    assert data("/.rr/x/y") is None
    for bad in ("/etc/passwd", "/.rr", "/.rrx/a", "/data"):
        assert data(bad) is not None, bad
    assert "only --ro-bind-data" in data("/.rr/a", "--bind-data")
    assert data("/.rr/a", fd="x5") is not None
    # a path bind may not land on /.rr either
    assert "only --ro-bind-data may use" in check("/usr", dest="/.rr/payload")


# ---------------------------------------------------------------- mount table


def test_bind_alias_refused() -> None:
    """Fixture ``mountinfo`` and a fake ``stat`` (no real bind mount is possible here)."""
    route = aliases.is_alias_of("/mnt/alias/inner", [PROTECTED], mountinfo=ls.MOUNTINFO_BIND,
                                stat=nothing)
    assert route and "mount table" in route
    assert aliases.is_alias_of("/opt/clean", [PROTECTED], mountinfo=ls.MOUNTINFO_BIND,
                               stat=nothing) is None


def test_overlay_alias_refused() -> None:
    route = aliases.is_alias_of("/merged/x", [PROTECTED], mountinfo=ls.MOUNTINFO_OVERLAY,
                                stat=nothing)
    assert route and "overlay" in route
    entries = aliases.parse_mountinfo(ls.MOUNTINFO_OVERLAY)
    assert aliases.overlay_dirs(entries[1]) == ["/lower1", "/home/user/secret", "/up", "/work"]
    assert aliases.overlay_dirs(entries[0]) == []


def test_parse_mountinfo_fields() -> None:
    entries = aliases.parse_mountinfo(ls.MOUNTINFO_BIND)
    assert [e.mount_point for e in entries] == ["/", "/mnt/alias", "/proc"]
    assert entries[1].root == "/home/user/secret" and entries[1].major_minor == "8:1"
    assert entries[1].fstype == "ext4" and entries[1].optional == ("shared:1",)
    escaped = "30 1 8:2 /a\\040b /m\\040n rw - ext4 /dev/sdb rw\n"
    assert aliases.parse_mountinfo(escaped)[0].mount_point == "/m n"


BAD_LINES = [
    "20 1 8:1 / / rw - ext4 /dev/sda1",  # three fields after the separator needed
    "20 1 8:1 / / rw ext4 /dev/sda1 rw",  # no separator
    "20 1 8-1 / / rw - ext4 /dev/sda1 rw",  # bad major:minor
    "x 1 8:1 / / rw - ext4 /dev/sda1 rw",  # bad id
    "20 1 8:1 / - ext4 /dev/sda1 rw",  # a field fewer before the separator
    "20 1 8:1 / / rw - ext4 /dev/sda1 rw extra",  # a field more after it
    "20 1 8:1 rel / rw - ext4 /dev/sda1 rw",  # a relative root
]


@pytest.mark.parametrize("line", BAD_LINES)
def test_malformed_mountinfo_fails_closed(line: str) -> None:
    with pytest.raises(aliases.MountInfoError):
        aliases.parse_mountinfo(line + "\n")
    with pytest.raises(aliases.MountInfoError):
        aliases.is_alias_of("/opt/x", [PROTECTED], mountinfo=line + "\n", stat=nothing)


VALID = "20 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw"
VALID_PLAIN = "20 1 8:1 / / rw - ext4 /dev/sda1 rw"


@given(st.sampled_from(["drop", "dup", "bad_dev", "no_sep", "extra_tail", "bad_id"]),
       st.integers(0, 5))
def test_mount_table_parsing_fails_closed(change: str, index: int) -> None:
    """Property 9."""
    parts = (VALID_PLAIN if change == "drop" else VALID).split(" ")
    if change == "drop":
        del parts[index % 6]  # one of the six mandatory fields (this line has no optional field)
    elif change == "dup":
        parts.insert(5, "x")  # an extra optional field is legal; combined with a bad tail it is not
        parts.append("tail")
    elif change == "bad_dev":
        parts[2] = "8:x"
    elif change == "no_sep":
        parts.remove("-")
    elif change == "extra_tail":
        parts.append("more")
    else:
        parts[0] = "id"
    with pytest.raises(aliases.MountInfoError):
        aliases.parse_mountinfo(" ".join(parts) + "\n")


def test_unreadable_mountinfo_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(aliases.sys, "platform", "linux")
    real_open = builtins.open

    def refuse(path, *a, **k):
        if str(path) == "/proc/self/mountinfo":
            raise PermissionError("denied")
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", refuse)
    with pytest.raises(aliases.MountInfoError):
        aliases.read_mountinfo()
    assert check("/opt/clean") == "cannot judge the mount namespace view"


def test_no_mount_table_off_linux(monkeypatch) -> None:
    monkeypatch.setattr(aliases.sys, "platform", "win32")
    assert aliases.read_mountinfo() is None


# ---------------------------------------------------------------- spellings


def spellings():
    pieces = st.sampled_from(["//", "/./", "/x/../", "/"])

    @st.composite
    def build(draw):
        parts = PROTECTED.strip("/").split("/")
        out = ""
        for part in parts:
            out += draw(pieces) + part
        if draw(st.booleans()):
            out += draw(st.sampled_from(["/", "//", "/.", "/y/.."]))
        return out.replace("///", "//")
    return build()


@given(spellings())
def test_normalisation_variants_refused(spelling: str) -> None:
    """Property 8: a spelling is refused as the plain path is."""
    assert aliases.is_alias_of(spelling, [PROTECTED], entries=[], stat=nothing)
    assert check(spelling) is not None
    assert aliases.is_alias_of("/proc/self/root" + PROTECTED, [PROTECTED], entries=[], stat=nothing)


@given(st.lists(st.text("abcdef", min_size=1, max_size=5), min_size=1, max_size=4))
def test_unrelated_paths_are_not_aliases(parts) -> None:
    path = "/srv/free/" + "/".join(parts)
    assert aliases.is_alias_of(path, [PROTECTED], entries=[], stat=nothing) is None


def test_excused_ancestor_inside_scratch_is_not_an_alias() -> None:
    # The Work folder's ancestor is protected, but a bind inside the Label's scratch is fine.
    ancestor = "/w"
    parsed = sandbox.parse_bwrap(["--unshare-all", "--tmpfs", "/tmp", "--bind", "/w/lab/C01-cwd",
                                  "/w/lab/C01-cwd", "--", "true"])
    assert sandbox.check_argv(parsed, "/w/lab", [ancestor], "/var/tmp", {}, {},
                              scratch_roots=["/w/lab/C01-cwd"], ancestor_only=[ancestor]) is None


def test_a_whole_file_system_mount_catches_a_second_mount_of_it() -> None:
    table = (
        "20 1 8:1 / / rw - ext4 /dev/sda1 rw\n"
        "30 20 8:2 / /data rw - ext4 /dev/sdb1 rw\n"
        "31 20 8:2 /sub /mnt/alias rw - ext4 /dev/sdb1 rw\n"
        "32 20 8:3 / /other rw - ext4 /dev/sdc1 rw\n"
    )
    route = aliases.is_alias_of("/mnt/alias", ["/data"], mountinfo=table, stat=nothing)
    assert route and "mount table" in route
    assert aliases.is_alias_of("/other/x", ["/data"], mountinfo=table, stat=nothing) is None
    # the root file system is not a reason to refuse everything that lives on it
    assert aliases.is_alias_of("/usr", ["/home/user"], mountinfo=table, stat=nothing) is None

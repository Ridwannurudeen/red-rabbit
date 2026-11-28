"""The compatibility and trust claims corrected by the isolation review."""

from pathlib import Path

from guarddrill.linuxiso import supervisor


def test_readme_explains_resolved_objects_and_proc_routes():
    text = (Path(supervisor.PACKAGE_DIR) / "README.md").read_text(encoding="utf-8")
    assert "resolved object" in text
    assert "/proc/self/root" in text and "/dev/fd" in text


def test_readme_calls_the_digest_a_consistency_check():
    text = (Path(supervisor.PACKAGE_DIR) / "README.md").read_text(encoding="utf-8")
    assert "consistency check" in text
    assert "same trusted directory" in text


def test_readme_states_stat_and_inotify_behavior():
    text = (Path(supervisor.PACKAGE_DIR) / "README.md").read_text(encoding="utf-8")
    assert "stat(" in text and "inotify_add_watch" in text
    assert "metadata" in text and "file contents" in text

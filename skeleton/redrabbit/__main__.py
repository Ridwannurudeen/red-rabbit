"""Entry point for ``python -m redrabbit``."""

import os
import sys

# Before any other import: the drill must write no bytecode (no __pycache__) into the repository it drills,
# whether or not the caller set PYTHONDONTWRITEBYTECODE. Children inherit the variable.
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
from redrabbit.replay import main  # noqa: E402

HARDEN_HELP = "prove and propose tests that close the holes of a drill"


def _help_with_harden() -> int:
    """The help of ``main``, then one block that lists ``harden`` (it has no parser of its own in ``main``)."""
    import contextlib
    import io

    captured = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(captured):
        try:
            main(["--help"])
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 0
    sys.stdout.write(captured.getvalue())
    sys.stdout.write(f"\nadditional command:\n  harden    {HARDEN_HELP}\n")
    return code


def _dispatch(argv: list[str]) -> int:
    if argv and argv[0] == "live":
        from redrabbit import live

        return live.main(argv[1:])
    if argv and argv[0] == "containment":
        from redrabbit import containment

        return containment.main(argv[1:])
    if argv and argv[0] == "harden":
        from redrabbit.hardener import cli

        return cli.run_harden(argv[1:])
    if argv == ["-h"] or argv == ["--help"]:
        return _help_with_harden()
    return main(argv)


if __name__ == "__main__":
    sys.exit(_dispatch(sys.argv[1:]))

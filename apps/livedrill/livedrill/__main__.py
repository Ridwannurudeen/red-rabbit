"""``python -m livedrill --context <Context_Dir> [--image rr-livedrill:1] [--port 8787]``.

There is no ``--host`` option: the service binds 127.0.0.1 only.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from livedrill import config
from livedrill.pin import PinError, load_pin
from livedrill.runner import DockerRunner
from livedrill.service import Service, serve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m livedrill", description=__doc__.split("\n")[0])
    parser.add_argument("--context", required=True, help="the Context_Dir built by livedrill.context")
    parser.add_argument("--image", default=config.DEFAULT_IMAGE, help="the image tag (default %(default)s)")
    parser.add_argument("--port", type=int, default=config.PORT)
    parser.add_argument("--grader-python", default=None, help="the Python 3.12 with pytest and hypothesis for the trusted grader (default: this one)")
    parser.add_argument("--scratch", default=None, help="a memory-backed folder for the grader's temporary files")
    args = parser.parse_args(argv)
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%SZ")
    try:
        pin = load_pin(args.context)
        runner = DockerRunner(image=args.image, context=args.context, grader_python=args.grader_python, scratch=args.scratch)
    except (PinError, ValueError) as exc:
        print(f"livedrill: {exc}", file=sys.stderr)
        return 2
    runner.sweep()
    serve(Service(pin, runner), args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

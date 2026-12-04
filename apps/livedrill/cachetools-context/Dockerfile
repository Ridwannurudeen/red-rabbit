# The worker image of the cachetools drill (rr-ctdrill:1). Build it from the Context_Dir:
#
#   python -m livedrill.ctcontext --clone <local clone of cachetools> --out build/ctctx
#   python -m pip download --only-binary=:all: --no-deps -r build/ctctx/requirements-ct-image.txt -d build/ctctx/wheels
#   docker build -f apps/livedrill/cachetools-context/Dockerfile \
#       --build-arg BASE=python:3.12-slim@sha256:<digest> -t rr-ctdrill:1 build/ctctx
#
# The pip download is the one step that needs the network; run it where that is allowed and check the
# wheels before the build. The build itself installs from build/ctctx/wheels only (--no-index).
#
# Unlike the parser image, this one holds pytest and the upstream tests: the edit is built by the server
# from a rule of the mutation grammar, never written by a visitor, so the suite may run in the same
# process as the edit and its verdict is trusted. The service starts the container with the flags of
# livedrill/runner.py (no network, read-only root, 64 MB tmpfs, 512 MB, 128 pids, nobody, no capabilities).
ARG BASE=python:3.12-slim
FROM ${BASE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY wheels /opt/wheels
COPY requirements-ct-image.txt /opt/requirements-ct-image.txt
RUN python -m pip install --no-index --no-deps --find-links /opt/wheels -r /opt/requirements-ct-image.txt \
    && rm -rf /opt/wheels /opt/requirements-ct-image.txt

# The pinned upstream tree (src, tests, LICENSE and the pytest.ini overlay), verified against manifest.json
# by livedrill.ctcontext, and the worker with the grader's observer and verdict rules.
COPY tree /opt/rr/tree
COPY manifest.json ctworker.py grader.py wire.py LICENSE.txt NOTICE.md /opt/rr/

RUN chown -R root:root /opt/rr && chmod -R a+rX,go-w /opt/rr

USER 65534:65534
WORKDIR /tmp
ENTRYPOINT ["python", "-I", "/opt/rr/ctworker.py"]
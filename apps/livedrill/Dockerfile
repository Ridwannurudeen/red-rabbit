# The image of the live drill. Build it from the Context_Dir, not from the repository:
#
#   python -m livedrill.context --repo . --out build/ctx
#   docker build -f apps/livedrill/Dockerfile --build-arg BASE=python:3.12-slim@sha256:<digest> \
#       -t rr-livedrill:1 build/ctx
#
# BASE is python:3.12-slim by default. No digest for it is committed in this repository, so the
# driver pins one with the build argument above (docker buildx imagetools inspect python:3.12-slim).
#
# The image installs nothing and holds no pytest: the trusted grader runs outside it. At run time the
# container has no network, a read-only root and a 64 MB tmpfs, and the service starts it with the flags of livedrill/runner.py.
ARG BASE=python:3.12-slim
FROM ${BASE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# The pinned package that the parser imports and the candidate worker. No pytest and no tests: the grader runs outside.
# Nothing is fetched here: every file comes from the Context_Dir, which verified it against pin.json.
COPY tree /opt/rr/tree
COPY manifest.json entry.py wire.py landlock.py seccomp.py /opt/rr/

# Root owns the files and nobody can only read them. The run writes to /tmp, which is a tmpfs.
RUN chown -R root:root /opt/rr && chmod -R a+rX,go-w /opt/rr

USER 65534:65534
WORKDIR /tmp
ENTRYPOINT ["python", "-I", "/opt/rr/entry.py"]

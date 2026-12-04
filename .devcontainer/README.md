# .devcontainer

The dev container for GitHub Codespaces: Python 3.12, a `.venv` built from `requirements-dev.txt` by `postCreateCommand`, and `PYTHONPATH` set to `skeleton`, `apps/guarddrill` and `apps/line`. The commands to run in it are in the section Try it in Codespaces of the top README.

The public exhibit report check (python -m guarddrill.report ... --check) runs under a dedicated build account with its own home directory, because the report builder refuses output that contains the login of whoever builds it, and an ordinary public word can be a login. Run it with `bash .devcontainer/public-report-check.sh` (it needs `sudo`). The CI `site` job runs the same script.

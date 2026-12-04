#!/usr/bin/env bash
# Runs the public exhibit report check (python -m guarddrill.report ... --check) under a dedicated
# unprivileged build account that has its own matching home directory. The report builder refuses
# output that contains the login of whoever builds it, so the public pages are checked under a
# login that is not ordinary public vocabulary. The scanner keeps its rule: building under any other
# account, including one named "agent", still refuses output that contains that login.
#
# Used by the "site" job of .github/workflows/ci.yml and by the Codespaces command in
# .devcontainer/README.md. Needs sudo. Writes nothing in the checkout: --check only compares.
set -euo pipefail

BUILD_USER="${RR_BUILD_USER:-rrbuild}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${RR_PYTHON:-$(command -v python)}"

if ! id "$BUILD_USER" >/dev/null 2>&1; then
  sudo useradd --create-home --shell /usr/sbin/nologin "$BUILD_USER"
fi
BUILD_HOME="$(getent passwd "$BUILD_USER" | cut -d: -f6)"

# The build account works on its own copy of the checkout, so it needs no access to the caller's home
# folder and git sees a checkout that the build account owns. The copy is removed on exit.
WORK="$(sudo -u "$BUILD_USER" mktemp -d "${TMPDIR:-/tmp}/rr-report-check.XXXXXX")"
trap 'sudo rm -rf "$WORK"' EXIT
sudo cp -a "$ROOT/." "$WORK/"
sudo chown -R "$BUILD_USER" "$WORK"
ROOT="$WORK"

cd "$ROOT"
sudo -u "$BUILD_USER" -H env -i \
  PATH="$PATH" HOME="$BUILD_HOME" USER="$BUILD_USER" LOGNAME="$BUILD_USER" \
  PYTHONPATH="$ROOT/skeleton:$ROOT/apps/guarddrill:$ROOT/apps/line" \
  PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 \
  GIT_CONFIG_PARAMETERS="'safe.bareRepository=explicit' 'core.fsmonitor='" \
  "$PYTHON" -m guarddrill.report --out docs \
    --drill apps/line/exhibit-self/results-before/drill-record.json \
    --drill apps/line/exhibit-self/results-after/drill-record.json \
    --drill apps/line/exhibit-self/results-reviewer/drill-record.json \
    --drill apps/line/exhibit-self/results-controls/drill-record.json \
    --drill apps/line/exhibit-cachetools/results/drill-record.json \
    --drill apps/line/exhibit-cachetools/results-reviewer/drill-record.json \
    --drill apps/line/exhibit-cachetools/results-reviewer-2/drill-record.json \
    --guard apps/guarddrill/exhibit-guard/results/before-record.json \
    --guard apps/guarddrill/exhibit-guard/results/after-record.json \
    --repo-url https://github.com/Ridwannurudeen/red-rabbit \
    --site-v2 --spot apps/line/exhibit-self/results-before/drill-record.json \
    --rabbits apps/line/exhibit-self --repo . --controls apps/line/exhibit-self/controls \
    --spot-ref 51296d916ca671e0e1fbe711e9657ae0b956eec3 --check

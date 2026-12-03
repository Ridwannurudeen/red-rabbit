#!/usr/bin/env bash
# Usage: bash drill-guard.sh <RR_SOURCE> <OUT> <VENV> [before|after]
# Runs the Line drill (gates: examples, full) against Guard Drill's own tests, inside private
# mount and network namespaces with no network. Linux or WSL, normal user, bwrap and unshare.
set -euo pipefail
variant=${4:-before}
case "$variant" in before|after) ;; *) echo "variant must be before or after" >&2; exit 2;; esac
unshare -Urmn -- bash -s "$1" "$2" "$3" "$variant" <<'EOS'
set -euo pipefail
rr_source=$1; out=$2; venv=$3; variant=$4
pin=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]+"/apps/line/exhibit-guard/pin.json"))["pin"])' "$rr_source")
mkdir -p "$out"
exec > >(tee "$out/run-log.txt") 2>&1

test "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)"
test "$(readlink /proc/self/ns/net)" != "$(readlink /proc/1/ns/net)"
mount --make-rprivate /
mount -t tmpfs -o size=1073741824 tmpfs /opt
mount -t tmpfs -o size=16777216 tmpfs /run
test -x /usr/bin/bwrap

export GIT_CONFIG_PARAMETERS="'safe.bareRepository=explicit' 'core.fsmonitor='"
export GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0

# Venv copy whose only Red Rabbit import path is the tmpfs source copy.
cp -a "$venv" /opt/rr-venv
site=/opt/rr-venv/lib/python3.12/site-packages
rm -f "$site"/__editable__*.pth "$site"/__editable___*_finder.py
printf '%s\n' /opt/rr-source/skeleton /opt/rr-source/apps/guarddrill > "$site/rr-source.pth"
mkdir -p /opt/rr-source /opt/rr-home /opt/out
(cd "$rr_source" && tar --exclude=__pycache__ --exclude=.pytest_cache --exclude=.hypothesis \
    -cf - skeleton apps/guarddrill apps/line/exhibit-guard) | tar -xf - -C /opt/rr-source
ex=/opt/rr-source/apps/line/exhibit-guard

# Throwaway checkout of the pin (a depth-1 fetch of that commit), then the setup commit.
git init -q -b main /opt/ct
git -C /opt/ct fetch -q --depth 1 "$rr_source" "$pin"
git -C /opt/ct checkout -q -B main FETCH_HEAD
test "$(git -C /opt/ct rev-parse HEAD)" = "$pin"
if [ "$variant" = after ]; then
    cp "$ex/setup-after/pytest.ini" /opt/ct/pytest.ini
    cp "$ex/setup-after/test_cli_after.py" /opt/ct/apps/guarddrill/tests/test_cli_after.py
    git -C /opt/ct add pytest.ini apps/guarddrill/tests/test_cli_after.py
    expect=$(printf '%s\n' apps/guarddrill/tests/test_cli_after.py pytest.ini)
else
    cp "$ex/setup/pytest.ini" /opt/ct/pytest.ini
    git -C /opt/ct add pytest.ini
    expect=pytest.ini
fi
git -C /opt/ct -c user.name="Red Rabbit drill" -c user.email=drill@localhost \
    commit -q -m "Setup commit for the guard-drill exhibit ($variant)"
test "$(git -C /opt/ct diff --name-only HEAD~1 HEAD)" = "$expect"
echo "checkout: /opt/ct, pin $pin, variant $variant, setup commit $(git -C /opt/ct rev-parse HEAD)"

run_env=(env -i PATH=/usr/bin:/bin LANG=C.UTF-8 LC_ALL=C.UTF-8 HOME=/opt/rr-home
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTEST_PLUGINS=_hypothesis_pytestplugin
    GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0
    GIT_AUTHOR_NAME="Red Rabbit drill" GIT_AUTHOR_EMAIL=drill@localhost
    GIT_COMMITTER_NAME="Red Rabbit drill" GIT_COMMITTER_EMAIL=drill@localhost
    "GIT_CONFIG_PARAMETERS=$GIT_CONFIG_PARAMETERS")
py=/opt/rr-venv/bin/python
contained() {
    (cd /opt && "${run_env[@]}" "$py" -B /opt/rr-source/apps/guarddrill/guarddrill/isolate.py \
        --backend bwrap -- "$@") </dev/null
}

set +e
contained sh -c '
    echo "--- containment install"
    "$1" -B -m redrabbit containment install /opt/ct &&
    echo "--- drill (examples, full)" &&
    exec "$1" -B -m redrabbit drill --repo /opt/ct --spec .kiro/specs/guard-drill \
    --rabbits /opt/rr-source/apps/line/exhibit-guard --out /opt/out/drill --gates examples full
' sh "$py"
drill_rc=$?
set -e
echo "DRILL_EXIT $drill_rc"
cp -a /opt/out/drill "$out/out" 2>/dev/null || echo "no drill output folder"
git -C /opt/ct worktree list
exit $drill_rc
EOS
test -f "$2/out/drill-record.json" || {
    echo "guard-drill exhibit did not produce drill-record.json" >&2
    exit 1
}
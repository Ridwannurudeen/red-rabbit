#!/usr/bin/env bash
# Runs the public exhibit report check (python -m guarddrill.report ... --check) under a dedicated
# unprivileged build account that has its own matching home directory. The report builder refuses
# output that contains the login of whoever builds it, so the public pages are checked under a
# login that is not ordinary public vocabulary. The scanner keeps its rule: building under any other
# account, including one named "agent", still refuses output that contains that login.
#
# The build account never sees the caller's checkout as it is on disk. It gets a private (0700)
# temporary folder that holds only the committed files of HEAD and the git objects of the exhibit
# commits the check reads. No .git folder of the caller, no ignored file, no untracked file is
# copied. The folder is removed on exit.
#
# Used by the "site" job of .github/workflows/ci.yml and by the Codespaces command in
# .devcontainer/README.md. Needs sudo. Writes nothing in the checkout: --check only compares.
set -euo pipefail

# The build account is fixed. It is not read from the environment.
readonly BUILD_USER="rrbuild"
# An existing account must hold none of these groups, or it is refused.
readonly PRIVILEGED_GROUPS="root sudo wheel admin docker"

# Refuses (returns 1) unless sudo itself denies the account. Run non-interactive, in the C locale.
# Accepted only when sudo exits with SUDO_DENIAL_STATUS and its whole output (stdout and stderr
# together) is exactly one line: "User <name> is not allowed to run sudo on <host>." with the name
# exact. Any grant listing, extra line (a host-resolution warning), prompt, empty answer or other
# status is a refusal, because the account is then not proven to be unprivileged.
# Real sudo 1.9 (Ubuntu 24.04) prints that line and exits 0 for -l -U of an account with no grant.
readonly SUDO_DENIAL_STATUS=0
require_no_sudo_grant() {
  local user="$1" raw answer status
  # The status is appended after the output, so trailing newlines of the output stay visible.
  raw="$(LC_ALL=C sudo -n -l -U "$user" 2>&1 && printf 'rc=0' || printf 'rc=%s' "$?")"
  status="${raw##*rc=}"
  answer="${raw%rc=*}"
  if [ "$status" = "$SUDO_DENIAL_STATUS" ] && [[ "$answer" == *$'\n' ]]; then
    answer="${answer%$'\n'}"
    if [[ "$answer" != *$'\n'* ]] \
      && [[ "$answer" =~ ^"User ${user} is not allowed to run sudo on "[^[:space:]]+\.$ ]]; then
      return 0
    fi
  fi
  echo "refused: build account $user has a sudo grant, or sudo could not prove it has none" >&2
  return 1
}
# Refuses (returns 1) an account that is root, has primary group 0, or belongs to a privileged group.
require_unprivileged() {
  local user="$1" uid gid group member
  uid="$(id -u "$user")"
  gid="$(id -g "$user")"
  if [ "$uid" -eq 0 ] || [ "$gid" -eq 0 ]; then
    echo "refused: build account $user is privileged (uid $uid, gid $gid)" >&2
    return 1
  fi
  require_no_sudo_grant "$user" || return 1
  for group in $PRIVILEGED_GROUPS; do
    for member in $(id -Gn "$user"); do
      if [ "$member" = "$group" ]; then
        echo "refused: build account $user is in the $group group" >&2
        return 1
      fi
    done
  done
}

# The commits whose objects the check reads: the exhibit pin of --spot-ref, the commit of the public
# sources of the redaction (skeleton/redrabbit/report/publicsrc.py, PUBLIC_COMMIT), and the commits that
# the spot record and the exhibit pin file name.
exhibit_commits() {
  local root="$1"
  {
    echo "51296d916ca671e0e1fbe711e9657ae0b956eec3"
    echo "0fb60a8f37aa5a242d3c13f7e761cb9fa9ff7b3f"
    sudo -u "$BUILD_USER" grep -hoE '"(base_commit|pin|source_commit)": *"[0-9a-f]{40}"' \
      "$root/apps/line/exhibit-self/results-before/drill-record.json" \
      "$root/apps/line/exhibit-self/pin.json" | grep -oE '[0-9a-f]{40}'
  } | sort -u
}

# Stage the committed public inputs of $1 (HEAD) into the private folder $2, owned by the build account.
stage_checkout() {
  local root="$1" work="$2" commit
  git -C "$root" archive --format=tar HEAD | sudo -u "$BUILD_USER" tar -x -C "$work"
  sudo -u "$BUILD_USER" git -C "$work" init -q
  for commit in $(exhibit_commits "$work"); do
    if git -C "$root" cat-file -e "$commit^{commit}" 2>/dev/null; then
      git -C "$root" rev-list --objects --no-walk "$commit" | cut -d' ' -f1 \
        | git -C "$root" pack-objects --stdout -q \
        | sudo -u "$BUILD_USER" git -C "$work" unpack-objects -q
    fi
  done
}

main() {
  local root python build_home
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  python="${RR_PYTHON:-$(command -v python)}"

  if id "$BUILD_USER" >/dev/null 2>&1; then
    require_unprivileged "$BUILD_USER"
  else
    sudo useradd --create-home --shell /usr/sbin/nologin "$BUILD_USER"
    require_unprivileged "$BUILD_USER"
  fi
  build_home="$(getent passwd "$BUILD_USER" | cut -d: -f6)"

  # mktemp -d makes a folder that only its owner, the build account, can enter.
  work="$(sudo -u "$BUILD_USER" mktemp -d "${TMPDIR:-/tmp}/rr-report-check.XXXXXX")"
  WORK="$work"
  trap 'sudo rm -rf "$WORK"' EXIT
  stage_checkout "$root" "$work"

  # The caller never enters the 0700 folder: the build account changes into it, inside its own process.
  sudo -u "$BUILD_USER" -H env -i \
    PATH="$PATH" HOME="$build_home" USER="$BUILD_USER" LOGNAME="$BUILD_USER" \
    PYTHONPATH="$work/skeleton:$work/apps/guarddrill:$work/apps/line" \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0 \
    GIT_CONFIG_PARAMETERS="'safe.bareRepository=explicit' 'core.fsmonitor='" \
    "$BASH" -c 'cd "$1" && shift && exec "$@"' rr-build "$work" \
    "$python" -m guarddrill.report --out docs \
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
}

# Run only when executed, so the functions can be tested by sourcing the file.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi

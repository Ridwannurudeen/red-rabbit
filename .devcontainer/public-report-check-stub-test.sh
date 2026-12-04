#!/usr/bin/env bash
# Stub test for require_no_sudo_grant in public-report-check.sh. Puts a stub "sudo" first on PATH that
# prints a chosen answer (STUB_OUT, printf %b) with a chosen exit status (STUB_RC), and checks which
# answers are accepted. Creates no account and calls no real sudo.
set -u
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
stub="$(mktemp -d)"
trap 'rm -rf "$stub"' EXIT
cat > "$stub/sudo" <<'EOF'
#!/usr/bin/env bash
[ "${LC_ALL:-}" = "C" ] || { echo "stub: LC_ALL is not C" >&2; exit 99; }
printf '%b' "${STUB_OUT-}"
exit "${STUB_RC:-0}"
EOF
chmod +x "$stub/sudo"
export PATH="$stub:$PATH"
# shellcheck source=public-report-check.sh
. "$here/public-report-check.sh"
set +e

fail=0
check() { # name expected(pass|refuse) status output
  local name="$1" want="$2" got
  STUB_RC="$3" STUB_OUT="$4" require_no_sudo_grant rrbuild 2>/dev/null
  if [ $? -eq 0 ]; then got=pass; else got=refuse; fi
  if [ "$got" = "$want" ]; then echo "ok   $name: $got"; else echo "FAIL $name: wanted $want, got $got"; fail=1; fi
}

D='User rrbuild is not allowed to run sudo on host1.\n'
check "denial, real status 0"                     pass   0 "$D"
check "denial, dotted host name"                  pass   0 'User rrbuild is not allowed to run sudo on ci-1.example.net.\n'
check "denial, status 1"                          refuse 1 "$D"
check "denial, status 2"                          refuse 2 "$D"
check "warning line before denial"                refuse 0 'sudo: unable to resolve host host1: Name or service not known\n'"$D"
check "warning line after denial"                 refuse 0 "$D"'sudo: unable to resolve host host1\n'
check "extra blank line after denial"            refuse 0 "$D"'\n'
check "extra blank line before denial"           refuse 0 '\n'"$D"
check "denial without final newline"             refuse 0 'User rrbuild is not allowed to run sudo on host1.'
check "denial for another user"                  refuse 0 'User rrbuild2 is not allowed to run sudo on host1.\n'
check "denial for a user ending in rrbuild"      refuse 0 'User xrrbuild is not allowed to run sudo on host1.\n'
check "denial with text prefix"                  refuse 0 'x User rrbuild is not allowed to run sudo on host1.\n'
check "denial with text suffix"                  refuse 0 'User rrbuild is not allowed to run sudo on host1. extra\n'
check "denial, localized wording"                refuse 0 'Der Benutzer rrbuild darf sudo nicht ausfuehren.\n'
check "grant listing, command args hold phrase"  refuse 0 'Matching Defaults entries for rrbuild on host1:\n    env_reset\n\nUser rrbuild may run the following commands on host1:\n    (ALL) NOPASSWD: /bin/echo User rrbuild is not allowed to run sudo on host1.\n'
check "grant listing, one line, status 0"        refuse 0 'User rrbuild may run the following commands on host1: (ALL) NOPASSWD: ALL\n'
check "grant listing holds denial line alone"    refuse 0 'User rrbuild may run the following commands on host1:\n    (ALL) ALL\nUser rrbuild is not allowed to run sudo on host1.\n'
check "empty answer, status 0"                   refuse 0 ''
check "empty answer, status 1"                   refuse 1 ''
check "password prompt, status 1"                refuse 1 'sudo: a password is required\n'
check "password prompt, status 0"                refuse 0 'sudo: a password is required\n'
check "answer carries rc= text"                  refuse 0 'User rrbuild is not allowed to run sudo on host1.\nrc=0\n'
exit "$fail"
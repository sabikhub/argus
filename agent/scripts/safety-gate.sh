#!/usr/bin/env bash
# Argus agent safety gate (see ../SAFETY.md).
#
# Fails if the crate source introduces Windows capture crates or any
# concealment / masquerading / anti-admin / capture-indicator-suppression /
# anti-AV item that the safety boundary forbids. Only cross-platform trait
# definitions and test fakes belong in argus-core. Run from the `agent/`
# directory (CI and pre-commit use it); exits non-zero on any match.
#
# This gate is a backstop, not a substitute for review: it checks that the
# forbidden *mechanics* are absent, and a person still has to confirm the
# naming and display-name rules in SAFETY.md when argus-svc/argus-session land.
set -euo pipefail

cd "$(dirname "$0")/.."

# Forbidden mechanics (checked across ALL crates):
#   SetFileAttributes / FILE_ATTRIBUTE_HIDDEN  - hiding the install
#   SE_DACL / SDDL deny strings                - locking out a local Administrator
#   SetWindowDisplayAffinity / WDA_*           - capture-indicator suppression
#   Add-MpPreference / ExclusionPath etc.      - anti-AV
FORBIDDEN='SetFileAttributes|FILE_ATTRIBUTE_HIDDEN|SE_DACL|D:\(D;|SetWindowDisplayAffinity|WDA_EXCLUDEFROMCAPTURE|WDA_MONITOR|av[- ]?exclus|Add-MpPreference|Set-MpPreference|Preference::AddExclusion|DefenderExclusion|MpCmdRun'

# Windows-API crates are only forbidden in `argus-core`, which must stay
# cross-platform and capture-free. `argus-svc`/`argus-session` legitimately
# depend on `windows` for service, token and (in 6b) capture work.
CORE_ONLY='winapi|\bwindows\b *='

# Masquerading: these names claim to be a Windows component (SAFETY.md forbids
# impersonation, not neutral names). Quoted literals only, so prose in a comment
# mentioning them does not trip the gate.
MASQUERADE='"(dwm|svchost|lsass|winlogon|csrss|smss|services|explorer|wininit|spoolsv)\.exe"'

fail=0

# grep -E exits 0 (match), 1 (no match), 2 (bad pattern / IO error). Only 1 is a
# pass; a 2 must be fatal, otherwise a broken pattern silently approves everything.
run_grep() {
  local pattern="$1" rc
  shift
  set +e
  grep -REn "$pattern" "$@"
  rc=$?
  set -e
  return "$rc"
}

check() {
  local label="$1" pattern="$2" rc
  shift 2
  run_grep "$pattern" "$@" && rc=0 || rc=$?
  case "$rc" in
    0) echo "FOUND ($label) — review against SAFETY.md" >&2; fail=1 ;;
    1) : ;;
    *) echo "safety gate broken: grep exited $rc for '$label' — fix the pattern" >&2; exit 2 ;;
  esac
}

check "forbidden mechanic" "$FORBIDDEN" crates Cargo.toml
check "masquerading as a Windows component" "$MASQUERADE" crates
check "Windows API crate in argus-core" "$CORE_ONLY" crates/argus-core

if [ "$fail" -ne 0 ]; then
  exit 1
fi
echo "clean: no concealment, masquerading, anti-admin or anti-AV items; argus-core stays cross-platform"

#!/usr/bin/env bash
# Argus agent safety gate (see ../SAFETY.md).
#
# Fails if the crate source introduces Windows capture crates or any
# concealment / anti-admin / capture-indicator-suppression / anti-AV item that
# the safety boundary forbids. Only cross-platform trait definitions and test
# fakes belong in argus-core. Run from the `agent/` directory (CI and pre-commit
# use it); exits non-zero on any match.
set -euo pipefail

cd "$(dirname "$0")/.."

if grep -RniE "winapi|\bwindows\b *=|SetFileAttributes|HIDDEN|SE_DACL|av[- ]?exclus|Add-MpPreference|Set-MpPreference|DefenderExclusion" crates Cargo.toml; then
  echo "FOUND — review against SAFETY.md" >&2
  exit 1
else
  echo "clean: no Windows crates or forbidden concealment/anti-AV items"
fi

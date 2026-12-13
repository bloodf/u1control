#!/bin/sh
# Looks for owner-specific details and secrets in the tracked text files and, with a commit range
# (sh scripts/check-privacy.sh BASE..HEAD), in that range's commit messages; it also lists the binary files the
# range adds or changes, which no pattern can read, for a look by hand. Keep matched text out of CI logs.
set -eu

cd "$(git rev-parse --show-toplevel)"
range="${1:-}"

# Private addresses, home paths (also Windows), the owner's host and e-mail names, PEM private keys, GitHub tokens,
# MAC addresses. The [x] brackets keep this file from matching itself.
pattern='(^|[^0-9.])10[.]25[.]([0-9]{1,3}[.][0-9]{1,3}([^0-9.]|$)|[^0-9]|$)|/[U]sers/[[:alnum:]_.-]+|/[h]ome/[[:alnum:]_][[:alnum:]_.-]*/|(^|[^[:alnum:]])[c]ortexos([^[:alnum:]]|$)|[[:alnum:]_.%+-]*([h]eitor|[m]orsch|[i]ngrid)[[:alnum:]_.%+-]*@[[:alnum:].-]+[.][[:alpha:]]{2,}'
pattern="$pattern"'|(^|[^[:alnum:]])[A-Za-z]:[\/]+[U]sers[\/]+[[:alnum:]_.-]|-----[B]EGIN [A-Z ]*PRIVATE KEY-----|(^|[^[:alnum:]_])[g]h[pousr]_[[:alnum:]]{20,}|(^|[^[:xdigit:]:-])([[:xdigit:]]{2}[:-]){5}[[:xdigit:]]{2}([^[:xdigit:]:-]|$)'
# JWT-like bearer tokens (case-sensitive). Allowed: the ui-foundation PrimeUI licence key bundled in app.js (U1-090).
jwt='[e]yJ[A-Za-z0-9_-]{20,}[.]'
allowed_jwt='eyJpZCI6IjRmYWE0NzViLTk3NjMtNDFlMi1iODgzLTJkZTdjMTI4M2QzNCIsInByb2R1Y3QiOiJwcmlt'

fail() { echo "Privacy check failed ($1). Replace owner-specific details with placeholders." >&2; exit 1; }

# grep exit status: 0 found, 1 nothing found, other: error.
check() {   # label status
  case "$2" in
    0) fail "$1" ;;
    1) ;;
    *) exit "$2" ;;
  esac
}

status=0
git grep -IqEi -e "$pattern" -- . || status=$?
check "tracked files" "$status"
status=0
git grep -IohE -e "$jwt" -- . | grep -vqF "$allowed_jwt" || status=$?
check "token in tracked files" "$status"

if [ -n "$range" ]; then
  status=0
  git log --format=%B "$range" | grep -qEi -e "$pattern" || status=$?
  check "commit messages" "$status"
  status=0
  git log --format=%B "$range" | grep -qE -e "$jwt" || status=$?
  check "token in commit messages" "$status"
  binaries=$(git diff --numstat --diff-filter=AM "$range" | awk -F '\t' '$1 == "-" { print $3 }')
  if [ -n "$binaries" ]; then
    echo "Binary files this range adds or changes; check them by hand (EXIF, screenshots, serials, addresses):"
    printf '%s\n' "$binaries"
  fi
fi

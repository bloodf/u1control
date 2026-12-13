#!/usr/bin/env bash
# Runs the checks the CI workflow runs, on this machine, and reports the result on GitHub as the
# "local-validate" commit status that branch protection requires on main.
#
# Usage: scripts/local_validate.sh            (validates HEAD, which must be pushed and the tree clean)
#        NO_POST=1 scripts/local_validate.sh   (runs the checks without posting a status)
#
# Needs: git, gh (logged in, with push access), node, Python 3.12 (python3.12 on PATH, or uv), Chrome.
# WORKERS (page test scenarios in parallel) defaults to 2.
set -euo pipefail

repo=bloodf/u1control
context=local-validate
root=$(git rev-parse --show-toplevel)
cd "$root"

if [ -n "$(git status --porcelain)" ]; then
  echo "local-validate: the working tree has changes; commit or set them aside first" >&2
  exit 1
fi
sha=$(git rev-parse HEAD)
post() {   # state description
  [ -n "${NO_POST:-}" ] && return 0
  gh api -X POST "repos/$repo/statuses/$sha" -f state="$1" -f context="$context" -f description="$2" >/dev/null
}
if [ -z "${NO_POST:-}" ] && ! gh api "repos/$repo/commits/$sha" >/dev/null 2>&1; then
  echo "local-validate: $sha is not on GitHub yet; push it first" >&2
  exit 1
fi

python=$(command -v python3.12 || uv python find 3.12)
spooler_ref=$(sed -n "s/.*vars.SPOOLER_REF || '\([^']*\)'.*/\1/p" .github/workflows/ci.yml | head -1)
work=$(mktemp -d)
trap 'status=$?; [ $status -ne 0 ] && post failure "failed on $(hostname -s), see the local log"; rm -rf "$work"; exit $status' EXIT

post pending "running on $(hostname -s)"
echo "== $sha, Spooler $spooler_ref, $("$python" --version)"
git clone -q --depth 1 --branch "$spooler_ref" "https://github.com/bloodf/spooler" "$work/spooler"

echo "== privacy"
sh scripts/check-privacy.sh

echo "== page build is reproducible"
(cd ui && npm ci --ignore-scripts && npm run build)
git diff --exit-code   # every generated file (page, build.json, vendored foundation modules, images)

echo "== plugin build"
"$python" scripts/build.py

echo "== tests"
WORKERS="${WORKERS:-2}" SPOOLER_SRC="$work/spooler" "$python" -m unittest discover -s tests

git diff --exit-code   # the checks must leave the tree as it was
post success "passed on $(hostname -s)"
echo "== local-validate passed for $sha"

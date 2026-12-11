#!/usr/bin/env bash
# Regenerate or check the brain's lockfiles (exact versions plus SHA-256 hashes).
#
#   scripts/lock.sh            # update requirements.lock and requirements-dev.lock
#   scripts/lock.sh --upgrade  # also move every package to its newest allowed version
#   scripts/lock.sh --check    # fail if the lockfiles no longer match pyproject.toml (used by CI)
#
# requirements.lock      what the brain needs to run
# requirements-dev.lock  that, plus tests, lint, pip-tools and the build backend
#
# Existing pins are kept unless pyproject.toml needs a change or --upgrade is given, so
# running this does not move versions by surprise. Run it with the brain's environment:
# it uses .venv/bin/pip-compile (override with LOCK_TOOL=/path/to/pip-compile). The variable
# is not called PIP_COMPILE on purpose: pip reads every PIP_* variable as one of its options.
set -euo pipefail
cd "$(dirname "$0")/.."

LOCK_TOOL="${LOCK_TOOL:-.venv/bin/pip-compile}"
[ -x "$LOCK_TOOL" ] || { echo "pip-compile not found at $LOCK_TOOL (install the dev lockfile first)" >&2; exit 1; }

COMMON=(--quiet --generate-hashes --strip-extras --allow-unsafe --no-emit-index-url)
RUNTIME=(-o)
DEV=(--extra dev --all-build-deps -o)

compile() {  # output_runtime output_dev [extra pip-compile flags...]
  local runtime="$1" dev="$2"; shift 2
  "$LOCK_TOOL" "${COMMON[@]}" "$@" "${RUNTIME[@]}" "$runtime" pyproject.toml
  "$LOCK_TOOL" "${COMMON[@]}" "$@" "${DEV[@]}" "$dev" pyproject.toml
}

# The header records the output path, which differs in --check mode. Compare the rest.
body() { grep -v '^#    pip-compile ' "$1"; }

case "${1:-}" in
  "")
    compile requirements.lock requirements-dev.lock
    echo "Lockfiles updated. Review the diff, then install with:"
    echo "  .venv/bin/pip install --require-hashes -r requirements-dev.lock"
    ;;
  --upgrade)
    compile requirements.lock requirements-dev.lock --upgrade
    echo "Lockfiles upgraded. Review the diff and run the tests before committing."
    ;;
  --check)
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    cp requirements.lock "$tmp/requirements.lock"
    cp requirements-dev.lock "$tmp/requirements-dev.lock"
    compile "$tmp/requirements.lock" "$tmp/requirements-dev.lock"
    status=0
    for name in requirements.lock requirements-dev.lock; do
      if ! diff -u <(body "$name") <(body "$tmp/$name") >"$tmp/$name.diff"; then
        echo "::error::$name is out of date with pyproject.toml. Run: brain/scripts/lock.sh" >&2
        cat "$tmp/$name.diff" >&2
        status=1
      fi
    done
    [ "$status" -eq 0 ] && echo "Lockfiles are up to date."
    exit "$status"
    ;;
  *)
    echo "Usage: $0 [--upgrade|--check]" >&2
    exit 2
    ;;
esac

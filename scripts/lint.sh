#!/usr/bin/env bash
# ruff check and ruff format --check.
#
#   scripts/lint.sh          report problems (exit 1 if there are any)
#   scripts/lint.sh --fix    first fix and format
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
case "${1:-}" in
	--fix) ruff='ruff check --fix . && ruff format .' ;;
	"") ruff='ruff check . && ruff format --check .' ;;
	*) die "unknown option: $1 (only --fix)" ;;
esac
ensure_image
run_tools sh -c "$ruff"

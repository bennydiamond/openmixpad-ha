#!/usr/bin/env bash
# The unit tests, against a fake device. Arguments go to pytest.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
ensure_image
run_tools pytest -q "$@"

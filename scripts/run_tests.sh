#!/usr/bin/env bash
#
# Run the pytest suite using the architecture that matches the installed wheels.
#
# This machine is Apple Silicon (arm64) and the packages in
# ~/Library/Python/3.9/lib/python/site-packages are arm64 wheels. A shell that is
# itself running under Rosetta reports x86_64, and the x86_64 slice of the
# universal /usr/bin/python3 then cannot load those arm64 extensions:
#
#   ImportError: .../pymupdf/_extra.so (have 'arm64', need 'x86_64')
#
# Any tool that runs the tests from such a shell (an agent harness, a CI step, an
# editor) therefore loses tests/test_extractor.py at collection time. Re-exec
# under the native slice when that happens so the suite always runs completely.
#
# Usage: scripts/run_tests.sh [pytest args...]
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-/usr/bin/python3}"

if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
    echo "note: shell is Rosetta-translated; running the native arm64 slice" >&2
    exec arch -arm64 "$PYTHON" -m pytest "$@"
fi

exec "$PYTHON" -m pytest "$@"

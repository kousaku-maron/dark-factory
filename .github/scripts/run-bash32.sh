#!/usr/bin/env bash
set -euo pipefail

# Runs ./dev/run-all.sh --shard <k>/<n> <entry point>... in a bash:3.2
# container, so `bash`, and every script that starts with
# #!/usr/bin/env bash, is the Bash 3.2 that macOS ships. For the test-bash32
# jobs in .github/workflows/check.yml. Locally it needs docker, a clone (the
# container cannot follow a worktree's .git file), and the static shellcheck
# release on PATH (a version manager's shim does not run in the container).
#
#   .github/scripts/run-bash32.sh --build                     # only builds the container's image
#   .github/scripts/run-bash32.sh <k>/<n> <entry point>...   # builds it first when it is not there
#
# The build is the only part that needs the network, so CI does it in a step of
# its own.

[[ $# -ge 2 || "${1:-}" == --build ]] || { echo "usage: $0 --build | <k>/<n> <entry point>..." >&2; exit 2; }
cd "$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)"
# bash:3.2 as of 2026-12, pinned so the image cannot change under the check.
DOCKERFILE="FROM bash:3.2@sha256:c96e207d53f6a1cd1758e53319fb534940b0715547f0db50b498e36db743015a
RUN apk add --quiet --no-progress git perl python3 coreutils curl procps nodejs jq"
IMAGE="dark-factory-bash32:$(cksum <<<"$DOCKERFILE" | cut -d' ' -f1)"
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker build --tag "$IMAGE" - <<<"$DOCKERFILE"
[[ "$1" != --build ]] || exit 0

# The container uses the runner's pinned shellcheck, mounted in, since the tests
# compare its output.
needs="$(./dev/select-tests.sh --needs "$@")"
shellcheck=()
if [[ "$needs" == *shellcheck* ]]; then
  shellcheck=(-v "$(dirname -- "$(command -v shellcheck)"):/opt/shellcheck:ro")
fi

# The tests run git in the checkout, which git refuses to do in a mount another
# user owns, so the container works on its own copy.
docker run --rm --pull=never \
  -v "$PWD:/src:ro" \
  ${shellcheck[@]+"${shellcheck[@]}"} \
  -e TESTS_SHARD="$1" -e GITHUB_ACTIONS \
  "$IMAGE" bash -c '
    set -e
    cp -R /src /work
    cd /work
    export PATH="/opt/shellcheck:$PATH"
    echo "$(bash --version | head -n 1)"
    ./dev/run-all.sh --shard "$TESTS_SHARD" "$@"
  ' bash "${@:2}"

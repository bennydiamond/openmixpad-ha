# shellcheck shell=bash
# Shared by the scripts in this directory (sourced, not run). Docker with Compose is the only prerequisite.

OPENMIXPAD_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export OPENMIXPAD_ROOT

info() { printf '\033[1m==> %s\033[0m\n' "$*" >&2; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker is not installed"
docker compose version >/dev/null 2>&1 || die "docker compose (the v2 plugin) is not installed"

export OPENMIXPAD_UID OPENMIXPAD_GID OPENMIXPAD_IMAGE_HASH
OPENMIXPAD_UID="$(id -u)"; OPENMIXPAD_GID="$(id -g)"
OPENMIXPAD_IMAGE_HASH="$(sha256sum "$OPENMIXPAD_ROOT/docker/Dockerfile" | cut -c1-16)"

dc() { docker compose -f "$OPENMIXPAD_ROOT/docker/compose.yaml" "$@"; }

# Builds the tools image when it is missing or its Dockerfile changed.
ensure_image() {
	local have
	have="$(docker image inspect --format '{{index .Config.Labels "mixpad.dockerfile"}}' openmixpad-ha-tools:local 2>/dev/null || true)"
	[ "$have" != "$OPENMIXPAD_IMAGE_HASH" ] || return 0
	info "Building the tools image"
	dc build tools >&2
}

# run_tools <command...>: run a command in the tools container, in the repository root.
run_tools() {
	local tty=(-T)
	[ -t 0 ] && [ -t 1 ] && tty=()
	dc --progress quiet run --rm "${tty[@]}" tools "$@"
}

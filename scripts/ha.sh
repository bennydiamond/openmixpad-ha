#!/usr/bin/env bash
# A Home Assistant on this PC, to try the integration against a real device.
#
#   scripts/ha.sh up         start it (http://localhost:8123; the first start takes a minute or two)
#   scripts/ha.sh check      onboard it, add the device through the real config flow, and exercise it
#                            (changes the light and two settings for a moment, then puts them back)
#   scripts/ha.sh restart    reload the integration's code (it is mounted read-only; edits need a restart)
#   scripts/ha.sh logs [-f]  its log
#   scripts/ha.sh down       stop it (keeps its configuration)
#   scripts/ha.sh reset      stop it and delete its configuration (back to the onboarding screen)
#
#   --device HOST            the device `check` adds (default: MIXPAD_DEVICE, from the environment or
#                            scripts/local.env, which is git-ignored)
#
# The container is the official image at the version the tests pin (docker/compose.yaml). Its sign-in is
# user "dev", password "mixpad-dev": a throwaway instance on this machine, not a real home.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; }
cmd="${1:-}"
case "$cmd" in -h|--help|"") usage; exit 0 ;; esac
shift
device="${MIXPAD_DEVICE:-}"
# shellcheck disable=SC1091
if [ -z "$device" ] && [ -f "$OPENMIXPAD_ROOT/scripts/local.env" ]; then
	. "$OPENMIXPAD_ROOT/scripts/local.env"
	device="${MIXPAD_DEVICE:-}"
fi
if [ "${1:-}" = --device ]; then
	[ $# -ge 2 ] || die "--device needs a value"
	device="$2"
	shift 2
fi

wait_for_ha() {
	info "Waiting for Home Assistant on :8123 (the first start takes a minute or two)"
	local tries=90
	while [ "$tries" -gt 0 ]; do
		tries=$((tries - 1))
		curl -fsS -m 3 -o /dev/null http://127.0.0.1:8123/api/onboarding 2>/dev/null && return 0
		curl -sS -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:8123/ 2>/dev/null | grep -q '^[23]' && return 0
		sleep 2
	done
	die "Home Assistant did not come up in 3 minutes (scripts/ha.sh logs)"
}

case "$cmd" in
	up) dc up -d ha-dev >&2; wait_for_ha; info "Up: http://localhost:8123  (user dev, password mixpad-dev once onboarded)" ;;
	down) dc stop ha-dev >&2; dc rm -f ha-dev >&2 ;;
	restart) dc restart ha-dev >&2; wait_for_ha ;;
	logs) dc logs "$@" ha-dev ;;
	reset) dc stop ha-dev >&2 || true; dc rm -f ha-dev >&2 || true; docker volume rm mixpad-ha-dev-config >/dev/null 2>&1 || true
		info "Configuration deleted; scripts/ha.sh up starts a fresh one" ;;
	check)
		[ -n "$device" ] || die "no device: pass --device IP or set MIXPAD_DEVICE"
		curl -fsS -m 3 -o /dev/null http://127.0.0.1:8123/ || die "Home Assistant is not running (scripts/ha.sh up)"
		ensure_image
		run_tools python tests/ha_live/check.py "${device#*@}" ;;
	*) die "unknown command: $cmd (see --help)" ;;
esac

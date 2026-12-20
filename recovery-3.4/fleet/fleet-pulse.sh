#!/usr/bin/env bash
# One private fleet pulse. Standalone Bash and curl, no Python, never call wake.
set -eu
set +x
umask 077
if [[ ${HATCH_HOOK_DRY_RUN:-0} == 1 ]]; then exit 0; fi
fail() { printf '%s\n' 'fleet_pulse_unconfirmed' >&2; exit 1; }
cfg="$HOME/hooks/config/fleet-pulse"
[[ -f "$cfg" && ! -L "$cfg" && -O "$cfg" ]] || fail
mapfile -t local_cfg < "$cfg"
[[ ${#local_cfg[@]} == 3 ]] || fail
agent=${local_cfg[0]}
origin=${local_cfg[1]}
client=${local_cfg[2]}
[[ "$agent" =~ ^[A-Za-z0-9_-]{1,64}$ && "$client" == /* && -x "$client" ]] || fail
# Numeric tailnet IPv4 only. Use the private connector from the existing hook.
[[ "$origin" =~ ^https?://100\.([1-9][0-9]{1,2})\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2}):([1-9][0-9]{0,4})$ ]] || fail
(( BASH_REMATCH[1] >= 64 && BASH_REMATCH[1] < 128 && BASH_REMATCH[2] < 256 && BASH_REMATCH[3] < 256 && BASH_REMATCH[4] <= 65535 )) || fail
proxy=${HTTPS_PROXY:-}
[[ "$proxy" =~ ^(https?://[^/[:space:]]+):[0-9]+/?$ ]] || fail
proxy="${BASH_REMATCH[1]}:3130"
# Keep proxy details out of command arguments and diagnostics. Never follow redirects.
export http_proxy="$proxy" https_proxy="$proxy" HTTPS_PROXY="$proxy" NO_PROXY='' no_proxy=''
unset ALL_PROXY all_proxy HTTP_PROXY
payload=$(printf '{"name":"%s"}' "$agent")
if ! result=$("$client" -q --silent --max-time 8 --connect-timeout 4 --max-filesize 512 \
  --proto '=http,https' --noproxy '' --header 'Content-Type: application/json' \
  --data-binary "$payload" --write-out '|%{http_code}' "$origin/fleet/pulse" 2>/dev/null); then fail; fi
[[ "$result" == "pulse-v1 $agent|200" ]] || fail

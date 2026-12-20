#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"
if /bin/bash "$HOME/hooks/scripts/fleet-pulse.sh" 2>/dev/null; then
  silent "pulse check complete" '{"wake":false}'
else
  # The VPS detects a missing pulse independently. Never pay for a model turn here.
  printf '%s\n' 'fleet_pulse_unconfirmed' >&2
  silent "pulse unavailable" '{"wake":false,"reason":"unconfirmed"}'
fi

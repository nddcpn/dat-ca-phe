#!/bin/bash
set -euo pipefail
set +x
source "$HATCH_HOOK_RUNTIME"
if /bin/bash "$HOME/workspace/agent-hub-recovery/run.sh" pulse 2>/dev/null; then
    silent "pulse check complete" '{"wake":false}'
else
    printf '%s\n' 'fleet_pulse_unconfirmed' >&2
    silent "pulse unavailable" '{"wake":false}'
fi

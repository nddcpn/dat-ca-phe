#!/usr/bin/env bash
# Silent on accepted or throttled beats. Never echo exceptions or transport data.
set -euo pipefail
umask 077
source "$HATCH_HOOK_RUNTIME"
if python3 -B "$HOME/hooks/scripts/team-heartbeat.py" >/dev/null 2>&1; then
  silent "team beat check complete" '{"checked":true}'
else
  wake "team heartbeat needs review" '{"reason":"heartbeat-unconfirmed"}'
fi

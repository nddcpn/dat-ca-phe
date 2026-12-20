#!/usr/bin/env bash
# Replace the old fleet daily launcher for one test identity. Run once per 300s.
set -euo pipefail
set +x
umask 077
source "$HATCH_HOOK_RUNTIME"
run_check() {
    local python result
    IFS= read -r python < "$HOME/hooks/config/fleet-python" || return 1
    [[ "$python" == /* && -x "$python" ]] || return 1
    result=$("$python" -B "$HOME/hooks/scripts/fleet-heartbeat.py" --scheduled) || return 1
    "$python" -c 'import json,sys
r=json.load(sys.stdin)
if r.get("beat") is False and r.get("reason") in ("throttled","in-progress","dry-run"):sys.exit(2)
d=r.get("reply",{})
sys.exit(0 if r.get("beat") is True and d.get("ok") is True and d.get("kind")=="daily" else 1)' <<< "$result"
}
if run_check 2>/dev/null; then
  wake "fleet self-check due" '{"reason":"daily-accepted"}'
else
  code=$?
  if [[ "$code" != 2 ]]; then printf '%s\n' 'daily_check_unconfirmed' >&2; fi
  silent "fleet check complete" '{"wake":false}'
fi

#!/usr/bin/env bash
set -euo pipefail
umask 077
source "$HATCH_HOOK_RUNTIME"
if ! RESULT="$(python3 -B "$HOME/hooks/scripts/poll_wake.py")"; then
  printf '%s\n' 'wake_poll_failed' >&2
  silent "wake poll unavailable" '{"wake":false,"reason":"poll-failed"}'
  exit 0
fi
if python3 -c 'import sys,json;sys.exit(0 if json.load(sys.stdin)["wake"] is True else 1)' <<<"$RESULT"; then
  wake "message-hub mail waiting" "$RESULT"
else
  silent "no wake due" "$RESULT"
fi

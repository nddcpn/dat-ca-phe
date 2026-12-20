#!/bin/bash
# Private, unprivileged staging entry. Generated constants are pinned by prepare.py.
set -euo pipefail
set +x
umask 077
# @PINS@
root="$HOME/workspace/agent-hub-recovery"
action="${1:-tick}"
[[ $# -le 1 ]] || exit 64
case "$action" in
 tick) source "$HATCH_HOOK_RUNTIME";;
 pulse|confirm|save|recheck) ;;
 *) exit 64;;
esac
if [[ ${HATCH_HOOK_DRY_RUN:-0} == 1 ]]; then
  if [[ "$action" == tick ]]; then silent "dry run" '{"wake":false}'; fi
  exit 0
fi
failure() {
    printf '%s\n' 'recovery_unconfirmed' >&2
    if [[ "$action" == tick ]]; then silent "recovery unavailable" '{"wake":false}'; fi
    exit 1
}
[[ -d "$root" && -O "$root" && ! -L "$root" ]] || failure
cd "$root"
for d in kit data; do
  [[ -d "$d" && -O "$d" && ! -L "$d" ]] || failure
done
if [[ "$action" == pulse ]]; then
    exec 9>"$root/pulse.lock"
else
    exec 9>"$root/lock"
fi
if ! /usr/bin/flock -w 3 9; then
    if [[ "$action" == tick ]]; then silent "recovery busy" '{"wake":false}'; exit 0; fi
    exit 75
fi
if [[ ! -e active ]]; then /usr/bin/mkdir -p -m 700 active || failure; fi
[[ -d active && -O active && ! -L active ]] || failure
verified() {
    local sum
    [[ -f "$1" && ! -L "$1" ]] || return 1
    sum=$(/usr/bin/sha256sum -- "$1") || return 1
    [[ "${sum%% *}" == "$2" ]]
}
repaired=0
restore_file() {
    local f="$1" hash="$2" temp
    if verified "active/$f" "$hash" && [[ -x "active/$f" ]]; then return 0; fi
    verified "kit/$f" "$hash" || return 1
    temp=$(/usr/bin/mktemp "active/.restore.XXXXXXXX") || return 1
    if ! /usr/bin/cp -- "kit/$f" "$temp" || ! verified "$temp" "$hash" ||
       ! /usr/bin/chmod 700 "$temp" || ! /usr/bin/mv -fT -- "$temp" "active/$f"; then
        /usr/bin/rm -f "$temp"; return 1
    fi
    repaired=1
}
# The separate fleet pulse can still work when no usable Python remains.
if [[ "$action" == pulse ]]; then
    [[ "$role" == fleet && -n "$curl_hash" ]] || failure
    restore_file curl "$curl_hash" || failure
    restore_file fleet-pulse.sh "$pulse_hash" || failure
    mapfile -t cpins < "$HOME/hooks/config/fleet-pulse" || failure
    [[ "${cpins[0]:-}" == "$agent" && "${cpins[2]:-}" == "$root/active/curl" ]] || failure
    /bin/bash active/fleet-pulse.sh
    exit $?
fi
verified kit/files.sha256 "$manifest_hash" || failure
while read -r digest f; do
    [[ "$f" =~ ^[a-z_]+\.py$ ]] || failure
    restore_file "$f" "$digest" || failure
done < kit/files.sha256
can_run() {
    [[ -x "$1" ]] && verified "$1" "$2" &&
    /usr/bin/timeout 5 "$1" -ISB -c 'import sys,ssl,sqlite3,fcntl,hashlib,urllib.request,uuid;sys.exit(0 if sys.version.split()[0]==sys.argv[1] else 1)' "$3" >/dev/null 2>&1
}
if can_run "$primary" "$primary_hash" "$primary_version"; then
    py="$primary"
else
    [[ -n "$reserve_hash" ]] || failure
    restore_file python "$reserve_hash" || failure
    can_run "$root/active/python" "$reserve_hash" "$reserve_version" || failure
    py="$root/active/python"
fi
run() {
    /usr/bin/timeout --kill-after=2 48 "$py" -ISB -c 'import sys;sys.path.insert(0,sys.argv.pop(1));import engine;sys.exit(engine.main())' \
       "$root/active" "$agent" "$role" "$chat" "$action" "$repaired"
}
if [[ "$action" != tick ]]; then
    if ! run 2>/dev/null; then failure; fi
    exit 0
fi
if ! result=$(run 2>/dev/null); then failure; fi
/usr/bin/flock -u 9
case "$result" in
  'wake review-required') wake "Interrupted work requires review" '{"reason":"review-required"}';;
  'wake fleet-self-check') wake "Fleet self-check due" '{"reason":"fleet-self-check"}';;
  'wake urgent'|'wake normal-batch') wake "Hub mail waiting" '{"reason":"mail"}';;
  'silent '*) silent "Recovery check complete" '{"wake":false}';;
  *) failure;;
esac

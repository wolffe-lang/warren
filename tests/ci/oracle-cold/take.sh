#!/usr/bin/env bash
# Called only after the caller takes the selected block, slot and light locks.
set -euo pipefail
umask 022
: "${COLD_SOURCE:?}" "${COLD_WORK:?}" "${COLD_RIG:?}" "${COLD_OUT:?}"
: "${COLD_RECORDER:?}" "${COLD_AUDIT:?}" "${COLD_TRANSFER_ROOT:?}" "${COLD_DRIVER_HEAD:?}"
mkdir -p "$COLD_OUT/home" "$COLD_OUT/tmp"
export HOME="$COLD_OUT/home" TMPDIR="$COLD_OUT/tmp" SHELL=/bin/sh ENV= BASH_ENV=
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
[ ! -e "$COLD_OUT/take.exit" ] && [ ! -e "$COLD_OUT/take.pid" ] || { echo 'REFUSED existing take'; exit 75; }
echo $$ > "$COLD_OUT/take.pid"
finish() { rc=$?; printf '%s\n' "$rc" > "$COLD_OUT/take.exit"; }
trap finish EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP
printf 'COLD-TAKE pid=%s source=%s driver=%s\n' "$$" "$COLD_SOURCE" "$COLD_DRIVER_HEAD"
bash "$COLD_AUDIT" --check-rig-manifest "$COLD_TRANSFER_ROOT/files.json" "$COLD_TRANSFER_ROOT" || exit 75
bash "$COLD_AUDIT" --check-rig-manifest "$COLD_RIG/transfer.json" "$COLD_RIG" || exit 75
actual=$(git -C "$COLD_RIG" rev-parse HEAD)
[ "$actual" = "$COLD_DRIVER_HEAD" ] || { echo 'REFUSED driver head'; exit 75; }
dirty=$(git -C "$COLD_RIG" status --porcelain)
[ -z "$dirty" ] || { echo 'REFUSED driver checkout is dirty'; exit 75; }
cd "$COLD_SOURCE"
# A failed real-engine dry exits before the recorder; it is not laundered
# into the package-pin red. The recorder repeats it as its heavy preflight.
status=0
python3 -I "$COLD_RIG/cold.py" dry > "$COLD_OUT/dry.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$COLD_OUT/dry.exit"
cat "$COLD_OUT/dry.log"
[ "$status" = 0 ] || exit 75
status=0
bash "$COLD_RECORDER" --output "$COLD_OUT/cold.record" --steps "$COLD_RIG/cold.manifest" \
    --keep-going --preflight 'python3 -I "$COLD_RIG/cold.py" dry' \
    --store "$COLD_OUT/gauntlet-store" || status=$?
printf 'COLD-TAKE raw-record-exit=%s\n' "$status"
exit "$status"

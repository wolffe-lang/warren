#!/usr/bin/env bash
# The caller acquires block, slot and light locks, in that order.
set -euo pipefail
umask 022
: "${COLD_SOURCE:?}" "${COLD_WORK:?}" "${COLD_RIG:?}" "${COLD_OUT:?}" "${COLD_SOURCE_HEAD:?}"
: "${COLD_RECORDER:?}" "${COLD_AUDIT:?}" "${COLD_TRANSFER_ROOT:?}" "${COLD_KIND:?cold, qualify or linux}"
case "$COLD_KIND" in cold) manifest=cold.manifest; dry=dry;; qualify) manifest=qualify.manifest; dry=dry;; linux) manifest=linux.manifest; dry=ready;; *) exit 64;; esac
mkdir -p "$COLD_OUT/home" "$COLD_OUT/tmp"
export HOME="$COLD_OUT/home" TMPDIR="$COLD_OUT/tmp" SHELL=/bin/sh ENV= BASH_ENV=
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
[ ! -e "$COLD_OUT/take.exit" ] && [ ! -e "$COLD_OUT/take.pid" ] || { echo 'REFUSED existing fixed take'; exit 75; }
echo $$ > "$COLD_OUT/take.pid"
finish() { rc=$?; printf '%s\n' "$rc" > "$COLD_OUT/take.exit"; }
trap finish EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP
bash "$COLD_AUDIT" --check-rig-manifest "$COLD_TRANSFER_ROOT/files.json" "$COLD_TRANSFER_ROOT" || exit 75
bash "$COLD_AUDIT" --check-rig-manifest "$COLD_RIG/transfer.json" "$COLD_SOURCE" || exit 75
actual=$(git -C "$COLD_SOURCE" rev-parse HEAD)
[ "$actual" = "$COLD_SOURCE_HEAD" ] || { echo 'REFUSED source head'; exit 75; }
cd "$COLD_SOURCE"
status=0
python3 -I "$COLD_RIG/fixed.py" "$dry" > "$COLD_OUT/dry.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$COLD_OUT/dry.exit"
cat "$COLD_OUT/dry.log"
[ "$status" = 0 ] || exit 75
export COLD_DRY_MODE="$dry"
status=0
bash "$COLD_RECORDER" --output "$COLD_OUT/fixed.record" --steps "$COLD_RIG/$manifest" \
  --keep-going --preflight 'python3 -I "$COLD_RIG/fixed.py" "$COLD_DRY_MODE"' \
  --store "$COLD_OUT/gauntlet-store" || status=$?
printf 'ORACLE-FIXED kind=%s raw-record-exit=%s\n' "$COLD_KIND" "$status"
exit "$status"

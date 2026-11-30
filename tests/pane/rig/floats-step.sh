#!/usr/bin/env bash
# Run by gauntlet-record's copied-script mode, from the committed checkout of
# the floats change (floats-linux.manifest) or of its one-hunk plant in the
# cursor's placement (floats-plant.manifest). `gate` runs the whole Linux
# gate. `rows` runs every row in the pane rows' default list, then the float
# pane-count refusal: the plant must turn exactly float-cursor-occluded red,
# which rig/plant_set.py reads from both records' rows steps. The rows' panes
# run /bin/sh with a home of their own (the rows set them).
set -euo pipefail
root=$PWD
. "$root/tools/toolchain-env.sh"
export HOME="$root/target/home" TMPDIR="$root/target/tmp" SHELL=/bin/sh
mkdir -p "$HOME" "$TMPDIR" target/native
case "${1:-}" in
 gate)
  python3 -I tools/vt/generate_version.py
  export WARREN_FUZZ_PROFILE=${WARREN_FUZZ_PROFILE:-pull-request}
  exec bash tools/gate linux
  ;;
 build)
  python3 -I tools/vt/generate_version.py
  "$WOLF" build --deny-warnings src/warren.lu -o "$root/target/native/warren"
  "$WOLF" build --deny-warnings src/pane_rows.lu -o "$root/target/native/pane-rows"
  ;;
 rows)
  rm -rf target/floats-rows && mkdir -p target/floats-rows && cd target/floats-rows
  st=0
  "$root/target/native/pane-rows" "$root/target/native/warren" || st=$?
  "$root/target/native/pane-rows" "$root/target/native/warren" float-pane-limit || st=$?
  exit "$st"
  ;;
 *) printf 'FAIL floats-rig unknown-step\n'; exit 2 ;;
esac

#!/usr/bin/env bash
# Run by gauntlet-record's copied-script mode, from the committed checkout of
# float shadows and drawing a float (float-shadow-linux.manifest) or of its
# one-hunk plant in the float damage function (float-shadow-plant.manifest).
# `gate` runs the whole Linux gate. `rows` runs the compose damage rows (one
# stream a size, among them float-shadow-cells, float-shadow-reads and
# compose-floats-property), then every row in the pane rows' default list: the
# plant must turn exactly compose-floats-property and float-shadow-reads red,
# which rig/plant_set.py reads from both records' rows steps. The pane rows run
# in target/prows; their panes run /bin/sh with a home of their own.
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
  "$WOLF" build --deny-warnings src/compose_damage_test.lu -o "$root/target/native/compose-damage"
  ;;
 rows)
  st=0
  "$root/target/native/compose-damage" 1 || st=$?
  rm -rf target/prows && mkdir -p target/prows && cd target/prows
  "$root/target/native/pane-rows" "$root/target/native/warren" || st=$?
  exit "$st"
  ;;
 *) printf 'FAIL float-shadow-rig unknown-step\n'; exit 2 ;;
esac

#!/usr/bin/env bash
# Run by gauntlet-record's copied-script mode, from the committed checkout of
# the console's mouse (console-mouse-linux.manifest) or of its one-hunk plant
# in the client's console entry bytes (console-mouse-plant.manifest). `gate`
# runs the whole Linux gate. `rows` runs every client row and the mouse
# transport test (read as one row, mouse-transport-test): rig/plant_set.py
# reads both records' rows steps for the plant's exact set. The client rows
# run in target/crows, as the gate runs them (a longer directory puts some
# rows' sockets past the path limit); their panes run /bin/sh with a home of
# their own.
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
  "$WOLF" build --deny-warnings src/client_rows.lu -o "$root/target/native/client-rows"
  ;;
 rows)
  st=0
  if "$WOLF" test src/mouse_transport_test.lu; then
    printf 'PASS mouse-transport-test\n'
  else
    printf 'FAIL mouse-transport-test\n'
    st=1
  fi
  rm -rf target/crows && mkdir -p target/crows && cd target/crows
  "$root/target/native/client-rows" "$root/target/native/warren" || st=$?
  exit "$st"
  ;;
 *) printf 'FAIL console-mouse-rig unknown-step\n'; exit 2 ;;
esac

#!/usr/bin/env bash
# Run by gauntlet-record's copied-script mode, from the committed checkout of
# floats in layout files and on the socket (float-files-linux.manifest) or of
# its one-hunk plant in the layout writer (float-files-plant.manifest). `gate`
# runs the whole Linux gate. `rows` runs the layout goldens, the layout file
# round trip and every session row: the plant must turn exactly
# layout-file-floats-goldens, layout-file-round-trip, layout-save-floats and
# saved-session-floats red, which rig/plant_set.py reads from both records'
# rows steps. The session rows' panes run /bin/sh with a home of their own.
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
  "$WOLF" build --deny-warnings src/layout_golden_test.lu -o "$root/target/native/layout-golden"
  "$WOLF" build --deny-warnings src/layout_file_rows.lu -o "$root/target/native/layout-file-rows"
  "$WOLF" build --deny-warnings src/session_rows.lu -o "$root/target/native/session-rows"
  ;;
 rows)
  # The layout goldens read tests/config/layout/ from the checkout's root; the
  # round trip and the session rows run in a directory of their own.
  st=0
  "$root/target/native/layout-golden" || st=$?
  rm -rf target/float-files-rows && mkdir -p target/float-files-rows && cd target/float-files-rows
  "$root/target/native/layout-file-rows" || st=$?
  "$root/target/native/session-rows" "$root/target/native/warren" || st=$?
  exit "$st"
  ;;
 *) printf 'FAIL float-files-rig unknown-step\n'; exit 2 ;;
esac

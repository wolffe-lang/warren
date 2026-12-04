#!/bin/sh
set -eu
exec python3 -I "${COLD_RIG:?}/fixed.py" engine "$@"

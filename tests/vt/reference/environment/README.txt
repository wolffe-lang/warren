Recorded capture environment

capture-packages.txt and capture-oracle.toml preserve the exact original
inputs whose hashes are recorded in reference/index.json and the parser
reference manifest. The original certificate package was acquired before the
live-to-snapshot source switch. These files describe that historical mixed
capture environment; they are not relabelled as the corrected runtime.

The current runtime uses the declared November 1 snapshot's certificate
package, 20260816ubuntu0.24.04.1. reference_environment.py admits exactly that
one-line inventory correction and no other package/base/snapshot/binary
change. Original capture manifests, capture head, inputs and expected screen
bytes remain unchanged. The real Linux gate must compare the reference's
screens strictly against the existing expected screens to qualify runtime
behaviour; a static provenance check is not that measurement.

The independently hashed .2 archive in ci/bootstrap remains TLS seed data,
not an installed runtime package.

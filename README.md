# warren

A terminal multiplexer written in [wolf](https://github.com/wolffe-lang/wolf-lang),
for PAX first, and measured on x86-64 Linux and macOS arm64 from the first
pull request. It takes its ideas from tmux, zellij and herdr, and none of
their code.

**Status: a working server and terminal client with sessions, panes, tabs,
modes, the hint bar, mouse clicks to focus panes or switch tabs, border
dragging, scrollback by the wheel or scroll mode with search, selection that
copies on mouse release and exports the copy to the terminal's clipboard
(OSC 52), and a first configuration file.** The repository holds the pins,
tiered CI, a pinned reference emulator with a cell-for-cell harness, a survey,
recorded corpus, and reference contracts for the emulator and protocol.
`src/vt/parser.lu` decodes split UTF-8 and recognises bounded terminal
sequences; its native test entry is `src/vt_parser_test.lu`, also runnable
under lupin from the staged source view below. The initial grid serves Unicode widths/combining marks, wide-pair
repair, cursor/erase/edit/SGR, tabs/index/scroll operations, saved cursors,
alternate-screen/reset/DEC-graphics/REP/alignment controls, bounded events,
query answers, deterministic dumps, bounded primary-history retention and
resize/reflow. Combining marks use a measured shared anchor, including
current-cell fallback at the first column. The width table is Unicode 15.1 with
explicit C-library-compatible exceptions; indicator pairs advance two cells.
Resize rows cover content/path independence, projected and
saved cursors, wide/combining glyphs, erased colour bars, alternate screens and
retained-capacity plateaus on native and lupin. `warren vt-dump` accepts raw
stdin/files and explicit recording replay. The gates compare 188 frozen corpus
streams, 113 measured anchor frames and live 200/5000-seed profiles with
bytewise/random feed boundaries and primary resize properties. Reference-report
limitations are explicit, never ignored fields or strict agreement. Assigned
scalar widths, actual 100 MB history retention and platform records have separate
measurement entries; PAX replay remains unavailable without a boot fixture.
`src/proto` implements bounded transport framing, message validation/encoding,
fragment assembly and connection-wide image acknowledgement sequencing;
[PROTOCOL](docs/PROTOCOL.md) fixes the bytes and [SERVER](docs/SERVER.md) is
the event-loop contract, with the server it describes in `src/server`.
`src/layout` holds tabs and split trees as data: their geometry, every
operation with its named refusals, and a canonical text dump
([LAYOUT](docs/LAYOUT.md)), held by hand-written goldens and seeded invariants
at five sizes. `src/client` is the terminal client ([CLIENT](docs/CLIENT.md)):
with no arguments `warren` attaches the terminal to the default session,
starting the server and the session when there are none; `warren new [-A]
[-d] [-s NAME]`, `warren attach -t NAME`, `kill-server` and `list-sessions` work,
several clients may share a session, and the server outlives the client that
started it. Behind the prefix (Ctrl-Space unless warren.toml sets another:
[CONFIG](docs/CONFIG.md)) a session splits into panes and
holds tabs, drawn with their borders and a bar (SERVER.md §8). While idle,
the hint line shows only the prefix; pressing it reveals its actions, and
leaving the prefix or a mode hides them again. In normal mode, Alt+\ splits
side by side, Alt+| stacks panes, Alt+t opens a tab and Alt+w closes a pane
(or its empty tab), asking before the session's final pane closes. Ctrl+t
and Ctrl+w remain available to programs. Tab clicks use the spans of the
client's acknowledged image, not labels shifted by later activity or renames;
per-connection hit maps are fixed-size and reused. The wheel over a pane whose
program asked for no mouse reports looks back through its history, three rows
a notch; prefix `[` opens the same scroll mode from the keyboard (`j k`,
PageUp/PageDown, `u d`, `g G`, `q` or Esc), where `?` and `/` search older and
newer rows for a text and `n` and `N` search again. Each client looks back on its own,
while the pane's output goes on. Dragging over a pane whose program asked for
no mouse reports (or with Shift, over one that did) selects text, and releasing
copies it into the session's register and, when the terminal takes OSC 52
writes, into the terminal's clipboard; prefix `]` pastes the register into the
focused pane. `warren.toml` ([CONFIG](docs/CONFIG.md)) decides whether programs
in panes may write the clipboard too; by default they may not. `vt-dump` is a diagnostic command.
[MAP](docs/MAP.md) separates what is planned from what is measured.

In 84 detached output tests against tmux 3.4 with equally bounded history,
Warren used less server CPU and finished sooner in 71 cases, and used less
peak server memory in 63. It finished sooner in every 80×24 test and every
wide-text test, but took 2.63 to 3.30 times as long as tmux for ASCII output
in full 240×80 panes.

## What is planned

- **A server and clients.** One server per user owns every pseudo-terminal and
  keeps a screen for each pane; clients attach over a Unix-domain socket, are
  repainted from the server's screens, and can detach and come back. A client
  that dies leaves the session running.
- **An emulator of its own.** Each pane is a terminal emulator for the common
  subset of xterm's control sequences: cursor motion, erase, insert and delete,
  scroll regions, SGR with 256 and true colour, the alternate screen, bracketed
  paste, SGR mouse reports, UTF-8 with wide and combining characters, titles,
  cursor shapes, and the device attribute and status answers. No sixel and no
  images. Its screens are held, cell for cell, to a pinned reference emulator.
- **Panes and tabs.** A split tree inside tabs, with layouts as a declarative
  file from the start. Floating panes: the layout module holds them
  (docs/LAYOUT.md, Floats); they are drawn above the tiled panes and moved
  and resized with their keys, their verbs and the mouse (docs/SERVER.md),
  and kept in layout files and saved sessions (docs/LAYOUT.md, Layout files).
- **Keys you can see.** Modes with an always-visible hint bar, plus a
  configurable prefix (Ctrl-Space by default).
- **Mouse on by default,** passed through to a program that asks for reports.
- **Scrollback and copy:** per-pane scrollback under a byte cap, search, a
  keyboard copy mode, an internal buffer and OSC 52 outward.
- **One TOML file** for configuration, and a command socket so that scripts
  can drive it: every command line verb with a target (`warren split-right -t
  work`), `warren list --json`, `warren send-keys` and `warren capture-pane`
  ([CLI](docs/CLI.md)). `send-keys` takes tmux's key names and sends what the
  key would type in the pane's mode; these differ from tmux: Home and End are
  sent as xterm types them (`ESC [ H`, `ESC [ F`), keypad Enter outside keypad
  mode as CR, and Ctrl with a key that has no control byte (C-1, C-Enter,
  C-BSpace and the like) as the key types it, where tmux sends nothing.
  `list --json` names each pane's working directory and where it was learnt:
  the directory its program last reported with OSC 7, the one `/proc` names,
  or the session's start ([CLI](docs/CLI.md), [TERM](docs/TERM.md)). A split
  starts in the working directory of the pane it splits, and a new tab in the
  session's start directory. This differs from tmux 3.4, which starts a split
  or a new window in the directory of the command's caller, or, from a key,
  the session's, and never where the pane reported.
  A script that reads a long answer slowly is never cut off while it reads at
  least 8 KiB in every two seconds on Linux, or 2 KiB on macOS, and is closed
  two seconds after it stops reading ([PROTOCOL](docs/PROTOCOL.md)). Those
  floors are a property of each host's socket rule and may differ on a host
  not listed here, PAX among them.
- **Layouts and working directories are saved and restored.** Running programs
  are not resurrected. On PAX they last one boot: PAX keeps its files in
  memory until it has storage, so after a reboot nothing is restored.

| Milestone | What | State |
|---|---|---|
| W0 | the map: pins, CI, the oracle, the survey, the prediction | in progress |
| W1 | the emulator | pure core/history/reflow, diagnostic CLI and full-frame/property gates |
| W2 | one pane; detach and attach | server, terminal client, new, attach, detach and a second client, with rows on Linux, macOS and PAX under QEMU; on an installed PAX image under QEMU a server started at the console outlives that console's logout |
| W3 | panes, tabs, the bar, keys | pure layout module; panes and tabs in the server, borders and the focus mark, the bar's lines (tabs with activity, bell and zoom marks, the mode, the clock); modes per client, the hint line and the key list from one key table, a minimal command line; the prefix set in warren.toml (`[keys] prefix`); turning the hint line off planned |
| W4 | mouse, scrollback, copy | pane/tab clicks, minimum-clamped border dragging, wheel and key scrollback per client, drag selection copied on release into the session's register and the terminal's clipboard (OSC 52), pasted with prefix `]`; programs' OSC 52 writes off unless `warren.toml` allows them; search in scroll mode |
| W5 | layouts, commands, persistence | ids and targets, every command line verb, `list --json`, `send-keys`, `capture-pane`, `source`, layout files, saved sessions and restore, with rows on Linux, macOS and PAX under QEMU |
| W6 | on the PAX image, on real hardware | on an installed PAX image under QEMU: attach or create (`new -A`), the console and ssh meeting in one server, rows over ssh, starting at login and the console logout; real hardware: the rows over ssh are ready, and no run is recorded |

## Machines and pins

| Role | Hardware / identity |
|---|---|
| Linux development witness | x86-64, rootless containers, bounded memory and pinned CPUs |
| macOS development witness | Apple Silicon arm64 |
| PAX witness | x86-64 under QEMU; real hardware at W6 |
| Compiler | wolf 0.2.46, whole release archives pinned by SHA-256 |
| Reference interpreter | lupin 0.1.63, pinned the same way |
| Standard library | wolf-std at commit `20e8daba`, the one the wolf archive bundles |
| Reference emulator | xterm 390 (Ubuntu `390-1ubuntu3`), binary SHA-256 pinned; run headless under Xvfb |
| Second black box | tmux 3.4 (Ubuntu `3.4-1ubuntu0.2`), binary SHA-256 pinned |
| Oracle image | Ubuntu 24.04 by digest, packages as the Ubuntu snapshot archive held them at `20261101T000000Z`, each locked by size and SHA512 |
| Release-builder image | the oracle image's base and snapshot, with clang 17.0.6 and lld 17 (Ubuntu `1:17.0.6-9ubuntu1`), locked the same way; it only builds the release tier |

`wolf-toolchain.toml` pins the archive bytes and the standard library's
commit and tree. `tools/fetch-toolchain.py` stages them into `.wolf-bin/`,
refuses anything whose digest differs, and replaces the bundled standard
library with the pinned one. `warren-oracle.toml`, `ci/packages.txt` and
`ci/oracle-binaries.lock` bind the oracle image's base, its whole package
list and each oracle binary; an image that differs in any of them is refused
before a row runs. Nothing is installed globally.

## Build and measure

```sh
bash tools/gate unit       # pins, tier planner, harness mutations, corpus digests; python3 only
bash tools/gate macos      # the above, the pinned toolchain, the build, the tests
bash tools/release-build   # Linux: builds the release-builder image and, in it, the release tier
                           # to target/release/warren (run it before tools/in-container)
bash tools/in-container    # Linux: builds the oracle image, holds it to its pins, runs
                           # `tools/gate linux` inside (WARREN_ENGINE=podman also works)
```

The oracle image holds reference binaries only, so the release tier's
compiler lives in an image of its own (`ci/release.Containerfile`,
`ci/release-image`): the same base digest and snapshot, clang-17 and lld-17
and what they need, each package locked in `ci/release-inputs.lock` and the
whole list pinned by `warren-release.toml` (`release-image-rows`).
`tools/release-build` builds the release tier there with clang-17 as the
release compiler and the link driver and lld as the linker, and keeps wolf's
own record of the build beside the binary. The gate's release leaf runs that
binary in the oracle image: the compiler's record must say the release tier
and match the binary by digest, the version must be the package's, and a
session must start. The two images share their base, so the release binary
asks for exactly the oracle image's glibc.

The oracle image is built with no network. Every package it installs is a
file of `ci/oracle-inputs.lock`, named by its size and SHA512 from Ubuntu's
signed package indexes: the live archive's for versions still current, the
snapshot's at `20261101T000000Z` for the rest. Before a build, `ci/oracle-inputs`
fetches each file from the first source that gives exactly those bytes: the
Actions cache, the archive's pool, Launchpad's librarian, then the snapshot
archive. The pool goes first because it stayed fast and whole through the
snapshot archive's outage of December 2026. A file no source gives ends with
`FETCH-FAILURE` and exit 75, not a gate verdict, and no build starts. With the
base image's own packages, the locked files are `ci/packages.txt` exactly.

`ci/build-network.py` checks every build instruction and the build output for
live archive acquisition. The recipe still points the image's apt sources at
the snapshot, which fetches nothing. CI caches by the same mode-aware input
identity the builder uses: the recipe, its inputs lock, the fetcher, the
builder, the build context and the build policy. A restored image is
still held to the complete package and binary pins (`ci/oracle-image`,
`WARREN_IMAGE_CACHE`); a cache hit is not pin evidence by itself.

`tools/in-container` starts every container with swap bounded by the memory
limit, as on the hosted runner, which has no swap, and starts the command with
no signal blocked or ignored. Before the gate it shows both: a container that
touches past its limit is ended by the kernel, and a command reads an empty
signal mask (`tools/container-rows`).

The compiled and checked tiers move the cells of a scrolling region with
one `List.copy_within`. Lupin 0.1.63 does not have that method. Its gate
runs the same package with just that cell move replaced by an overlap-safe
scalar loop in `target/lupin/src`; it does not change the compiler's sources.
The parser's additional entries can be run after staging the tools:

```sh
root=$PWD
python3 -I tools/vt/generate_version.py # also done by tools/gate before builds
. tools/toolchain-env.sh
stage_lupin_source
"$LUPIN" run "$LUPIN_SRC/vt_parser_test.lu"
"$LUPIN" run "$LUPIN_SRC/vt_hostile_test.lu"
"$LUPIN" run "$LUPIN_SRC/vt_bench_test.lu"
"$WOLF" build --deny-warnings src/vt_fixture_test.lu -o target/parser-fixture
python3 -I tests/vt/parser_reference.py "$PWD/target/parser-fixture"
python3 -I tests/vt/parser_reference.py "$LUPIN" run "$LUPIN_SRC/vt_fixture_test.lu"
```

Nineteen extra synthetic reference screens are committed under
`tests/vt/parser-reference/`. Seventeen drive a **parser projection** of
printed text and titles: sixteen agree and one uses the named D8 policy
(DEL is dropped from a title, rather than changed to `?`). The other two
measure a one-row region. Those parser projections are not whole-screen
comparisons. Current whole-frame comparisons cover eight cases, 156 census
streams and five recordings, plus the frozen 32-seed baseline. Named divergences
and source-triggered report limits have complete-frame fixtures; repaired D9/D13
and split D15 reference inputs and D10's failed raw reports never become
candidate-derived goldens. The fresh drive names a possible `DCH-tail-wide-report`
when the start of the vacated span and the last column both held wide
continuations before a deletion. It still compares the complete frame when the
reference reads agree. Only a cell-report disagreement on a traced row in the
active screen excludes the comparison; a missing or malformed report stays
red. Every case still runs candidate replay and resize checks. The drive reports
possible and observed exclusions separately and fails after running the cases
if more than five complete-frame comparisons were excluded.
The Linux drive records 200 requested-4KiB streams with bytewise/random
P2 and primary content/rendition/resize-path checks; the nightly profile uses
5000 seeds. Both profiles' step limits and drive deadlines are sized from the
measured pace, and each limit is held to at least twice the slowest green gate
step measured on hosted runs (`ci/tiers.py`). A seed whose failure is a known defect is listed
in `tests/vt/fresh-known.json` with the issue that tracks it and the failures it
shows: it prints `KNOWN` and does not fail the drive while it fails exactly so,
and it fails the drive as `FIXED` once it passes, until its fix removes it from
the list. Each rule records its source triggers, permitted field deltas and
case counts; an unexplained difference remains red. The assigned-scalar width
sweep permits zero non-control differences.
The finite hostile row uses capped
regions, and the measurement entry reports retained region charge and feed
rate separately from process startup. The [emulator contract](notes/wr00-draft-wr01-emulator.md)
defines the invariants and named reference divergences.

The gate prints one `START`/`END name exit=N` pair per step. No step skips:
a missing oracle is red. Row programs that build large screens run under a
peak bound stated beside their step (`tools/vt/peak_bound.py`): one that grows
past it is a red row naming its peak, not a job the kernel ends with no name.

What the Linux gate measures today is the harness, not a multiplexer:

- **Eight cases** whose expected screens are committed, three of them
  written by hand from the control-sequence document before any take. Each
  is dumped twice and both takes must be identical.
- **Three planted mutations**, on the live dumps and on the committed ones:
  a wrong attribute, a wrong cursor position and a dropped wide-character
  continuation must each go red at its own row.
- **A census of 156 small streams** that isolate one question each (what
  clears a pending wrap, what an erased cell keeps, malformed input). Their
  dumps are held by digest; `tests/vt/census.txt` is the readable form.
- **32 seeded fuzz streams** and **five recordings** (yew twice, one under
  resize; quarry; pelt with its completion menu; den's log), dumped twice and
  held by digest.
- **Session rows against tmux:** what it tells a pane, that its text and
  cursor agree with the reference on six cases, how it sizes a session
  shared by two clients, its split sizes, zoom, the border cells it marks for
  the focused pane, and that a killed pane's program ends.
- **The CPU a pane's output costs, against tmux** (`feed-cpu-vs-tmux`, on
  the release build): the drive of #138. A fresh server holds one 80x24
  session whose second tab runs `cat` of a 64 MiB text file, made from
  #138's recipe and held to its digest, and the server's own CPU is read
  until it has been still for a second. tmux 3.4 runs the same drive with
  `history-limit 50000`, as #138 measured it, and runs it again as a
  control. The release build must use at most #138's bar of 2.0 times
  tmux's CPU, with tmux and tmux again within 3% of each other. Until the
  scroll path stopped walking each wrapped row twice on every scroll (#174),
  the bound was a regression guard of 2.25: on a dedicated machine the
  build read about 2.0 times tmux on this drive, so a bound of 2.0 would
  have decided each run by chance. At 50,000 lines tmux keeps about twice the rows warren's 2 MiB
  history ring holds on this text. The step has no tier of its own: it runs
  wherever the Linux gate runs (the `ci` label, `full-matrix`, trunk pushes,
  the nightly and a dispatch). It runs 2 warm-up and 15 measured rounds and
  reports the spread of paired tmux ratios, including when the 3% control
  fails.
- **What two watchers cost that drive** (`feed-cpu-with-watchers`, on the
  release build, in the same runs): the same 64 MiB drive of the release
  build alone, with two watchers subscribed to every event kind, and alone
  again as the control, in rotating order. The watched median against the
  unwatched, and the control's, are printed: reported, not held, until three
  hosted runs give the control band, from which a bound is then chosen. The
  prediction is that two watchers add under 1%.

[SCREEN-DUMP](docs/SCREEN-DUMP.md) describes the dump, how the reference is
read, every normalisation by name, and what the mechanism cannot show.
[SURVEY](docs/SURVEY.md) and [TERM](docs/TERM.md) are the survey and the
recommendation on what programs inside are told.

The protocol-specific entry points are `src/protocol_rows.lu` (all 21 type
goldens, round trips/truncations, wide/full coverage, fragments, stale ACK,
repaint byte costs and a pure partial-write model) and
`src/protocol_fuzz.lu` (10,000 bounded deterministic malformed inputs, Linux
under a memory cap). `tests/proto/rig/` records native, checked and lupin
runs separately. `src/protocol_test.lu` puts the compact real-codec rows in
the ordinary `wolf-test` gate; `src/protocol_small.lu` is their explicit
checked/lupin entry point. Live socket/pty and renderer/model-cell comparisons belong
to the [one-pane implementation contract](notes/wr02-draft-wr03-one-pane.md),
not to the pure codec's evidence.

Quick-key terminal rows require exact tab counts after an ordered UI barrier,
including deliberately late activity marks in all three input encodings;
`src/tab_labels_test.lu` holds their pure label predicate. Focus-byte rows
cover both a coalesced prefix/action and a separately drawn prefix. Every
emitted cell must differ from the preceding image; [SERVER](docs/SERVER.md)
states the measured byte arithmetic and headroom.

Unlabelled pull requests run the unit gate. The `ci` label requests the Linux
gate, and `full-matrix` requests Linux and macOS. The nightly run and a manual
dispatch run everything. A push to `trunk` runs everything too, except the
macOS gate when a pull request or dispatch run at the same commit, over the
same tree, already ran it green; the run names that run.

## Layout

| Path | What |
|---|---|
| `src/vt/` | the emulator: parser, grid, scrollback (pure) |
| `src/proto/` | the wire protocol's frames (pure) |
| `src/layout/` | tabs and the split tree: geometry and operations ([LAYOUT](docs/LAYOUT.md)) (pure) |
| `src/server/` | the server: its event loop, sessions, panes and tabs, the compositor ([SERVER](docs/SERVER.md)) |
| `src/server_model/` | pure connection transitions/actions, without I/O |
| `src/client/` | the client: input parser and renderer |
| `src/cmd/` | `warren <verb>` and the command dispatcher |
| `src/config/` | the configuration and layout files |
| `tools/oracle/` | the reference emulator's driver, the dump format and comparison |
| `tools/corpus/` | the pty recorder and the seeded fuzz generator |
| `tools/session/` | session rows against tmux |
| `tests/vt/`, `tests/corpus/` | cases, the census, recordings, digests |
| `notes/` | emulator, protocol and implementation contracts |

The three pure modules do no I/O. They are tested on every host and under the
reference interpreter.

## Clean room

May be read: ECMA-48; xterm's control-sequences document; the VT100, VT220 and
VT520 manuals; the terminfo(5) and termios(3) manual pages; pty(7), unix(7),
epoll(7) and signal(7); and the manuals, READMEs, changelogs and default
configuration files of tmux, zellij, screen and herdr, as documents. All of
those programs may be run as black boxes.

Never read: the source of tmux, zellij, screen, herdr, dvtm, abduco or mosh;
of any terminal emulator (xterm, alacritty, kitty, wezterm, foot, vte,
libvterm, libtsm, st); of ncurses, termwiz or the vt100 and vte crates; or of
any operating-system kernel.

Organisation-owned terminal/session programs may be consulted without
opening a kernel implementation. PAX readiness is read from its public
probe notes and black-box results.
[SOURCES](docs/SOURCES.md) records what was actually consulted.

## Licence

GPL-3.0-or-later with the wolf Training Data Permission.
See `LICENSE` and `LICENSE-TRAINING-DATA`.

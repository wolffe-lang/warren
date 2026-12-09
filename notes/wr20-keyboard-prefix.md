# Kitty keyboard reports on the prefix path, and no keyboard mode asked for

Written before the rows, at trunk `05aae1f`, and kept with what they then showed. The issue is warren#69: no row
drove the prefix or pane mode as kitty keyboard reports through the real client, and nothing held the documented
policy that the client never asks the terminal for that protocol.

## What was measured first

A throwaway probe drove a native build of trunk's client in a pseudo-terminal on an Apple M2 Mac under macOS 15.5,
at 80x24, its pane `/bin/sh` with a home of the probe's own, and counted panes with `warren list --json`:

- Ctrl-Space, `w` and `|`, each as a press then a release (`CSI 32;5:1u CSI 32;5:3u`, `CSI 119;1:1u
  CSI 119;1:3u`, `CSI 92:124;2:1u CSI 92:124;2:3u`), made exactly two panes and left pane mode on; a repeat of `|`
  made three; a release sent alone half a second later left three.
- The same keys without alternate keys (`|` as `CSI 92;2:Nu`, the base key with Shift) gave the same counts, and so
  did a terminal sending only Ctrl-Space as a report and `w` and `|` as text.
- Behind a prefix set to `C-a` in `warren.toml`, the same keys made two panes, and Ctrl-Space pressed and released,
  then `x`, reached `od` as `00 78 0a`.
- No client output held a kitty push, pop, query or set, nor xterm's modifyOtherKeys, across attach and detach, the
  session ending, the server stopping, a refusal, a terminate signal and the console policy.

So the path was right and unwatched. This change adds rows and documentation; no client, server or key-table code
changes.

## Prediction

1. The three prefix rows pass when first run, and every other client row still passes: coverage, not a repair.
2. `keyboard-mode-not-requested` passes: its scanner names each of five request forms spliced into a real attach
   transcript and passes over eight near misses.
3. A request planted at attach (`CSI > 1 u` after `CSI ? 1049 h`) turns that row red alone while the scan lives only
   in the row.
4. With the scan in the shared restore checks, the same plant also turns red every existing row that ends a client
   through them.
5. A planted release that acts as a press turns the two prefix rows red with a missing split (the prefix's own
   release ends the prefix) and `pane-csi-u-repeat` red with a fourth pane; the keyboard unit and the event-encoded
   quick rows go red too. The legacy and default-encoded quick rows, `split-e2e` and the request row stay green.

## The rows

All four are client rows (`src/client_rows.lu`, the default list, so the gate's `client-rows` step runs them on
every host that runs it). Keys are kitty report bytes, `CSI code[:shifted] ; mods[:event] u`.

- `prefix-csi-u-press-release`: Ctrl-Space, `w` and `|`, each pressed then released in one write, with alternate
  keys; exactly two panes and the mode field `PANE`. Then a repeat of `|`: exactly three. Then Escape, the HELP
  barrier, and exactly three still.
- `pane-csi-u-repeat`: pane mode by the legacy prefix; `|` pressed and repeated without alternate keys (the base key
  with Shift): exactly three panes. Then the release, alone, after the third pane is drawn; after the barrier,
  exactly three.
- `prefix-csi-u-configured`: `warren.toml` in the row's own `XDG_CONFIG_HOME` sets the prefix to `C-a`, which the
  idle hint must name. C-a, `w` and `|` pressed and released: exactly two panes in `PANE`. Then, in the focused
  pane, the rows' own byte probe reads exactly `00 78` for Ctrl-Space then `x`, each pressed and released.
- `keyboard-mode-not-requested`: a client under the terminal policy attaches and detaches, and its bytes hold no
  kitty push (`CSI > N u`), pop (`CSI < N u`), query (`CSI ? u`) or set (`CSI = N ; M u`); then the scanner is
  checked against that transcript, naming each of five request forms spliced after its `CSI ? 1049 h` and passing
  over eight near misses spliced in the same place; then a console-policy client attaches to the same session and
  detaches, and a refused client ends, each without a request.

The two shared end checks, `restored()` for a client that took the terminal and `ends_plain()` for a command that
took none, run the same scan, so each row that ends a client through them holds the policy on its own way out.

## Plants

Each is one commit, one file and one hunk, kept off this line.

**A request at attach.** `enter_bytes` writes `CSI > 1 u` right after `CSI ? 1049 h`.
- Before the shared checks scanned: red at `keyboard-mode-not-requested` alone, 1 row of 45.
  - The first such run named the right row for the wrong reason. The row checked its scanner before the client's own
    bytes, so the planted request read as a near miss.
  - The row now scans the client's bytes first, and the run reads "the terminal client asked for a keyboard mode:
    ESC[>1u at byte 8".
- After the shared checks scanned: red at 32 rows of 45.
  - The request row and the three prefix rows.
  - 28 existing rows that end a client through `restored()` or `ends_plain()`. Linux adds `memory-bounded`.
  - Before the run I had counted 27: `clipboard-console` was wrongly in, and `console-term-linux-overridden` and
    `console-term-other` were wrongly out. The run's list stands.
- Thirteen existing rows stay green under it:
  - the four console-policy rows with their own end checks (`clipboard-console`, `console-mouse`,
    `console-term-linux`, `console-term-linux-variable`);
  - four rows whose clients are commands that take no terminal (`new-a-detached`, `unknown-verb`, `session-names`,
    `reply-slower-than-a-second`);
  - the two teardown fixtures;
  - `kill-reported`, where KILL runs nothing;
  - `terminal-gone`;
  - `window-too-large`, which is refused before the terminal is taken.

**A release that acts.** The early return for event type 3 in the parser is deleted, so a release falls through and
acts as a press. Prediction 5 above gives what it should turn red.
- The gate stops at its first red step. The keyboard unit runs before the client rows, so a whole-gate run of this
  plant can name only the keyboard unit.
- The client rows' reds come from a run of the steps themselves that does not stop at a red one.

## Decisions

- The rows count panes from `list --json` after the HELP barrier rather than reading borders, so a count is exact.
- `pane-csi-u-repeat` enters pane mode by the legacy prefix, so that a release which acts shows as an extra pane.
- The scan covers the kitty protocol's four request forms only. xterm's modifyOtherKeys is a different protocol,
  with a different source, and is not what the issue asks about; none of its requests was seen either.
- The scan runs in the shared restore checks as well as in its own row, so each existing way out holds the policy.
- No keyboard mode is requested. Asking for one would change the outer terminal's state and need its own restore on
  every way out; that is a separate decision.

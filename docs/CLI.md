# The command line: verbs, targets, ids, exit statuses

`warren VERB [-t TARGET] [-c DIR] [ARGUMENT...] [-- CMD [ARG...]]` sends one command to the server over
the same socket clients attach through, prints the server's answer (standard
output and standard error), and exits with the answer's status.

## Exit statuses

| status | meaning |
|---|---|
| 0 | done |
| 1 | the server refused the verb; the reason is on standard error |
| 2 | a usage error: an unknown verb, a missing or extra argument |
| 3 | no server answered (`warren: no server is running`) |

## Verbs

The server's own verbs take no target:

| verb | what it does |
|---|---|
| `kill-server` | stops the server; every attached client is told |
| `list-sessions`, `ls` | one line a session: `NAME: COLSxROWS (N attached)` |
| `new-session [-A] [-c DIR] [-l LAYOUT] [NAME]` | makes a session (named by the lowest free number when no name is given) and prints its name; its first pane's program starts in DIR; with `-l` its tabs, panes, focus, zoom and active tab are the layout file's (LAYOUT.md), and DIR is its start directory; with `-A` (which needs NAME), when session NAME exists it prints NAME and makes nothing, applying neither `-c` nor `-l` |
| `list --json` | the server's sessions, tabs and panes as one JSON object (below) |

Two verbs act on a pane but are not command line verbs (they print, or type
for a program): `send-keys` and `capture-pane`, each below. They take
`-t TARGET` among their own options.

Every verb of the command line (`:` in a client) is also a verb here, read by
the same parser, so a verb and its `:` line always mean the same action:
`split-right`, `split-down`, `focus-next`, `zoom`, `equalize`, `close-pane`,
`new-tab`, `close-tab`, `next-tab`, `previous-tab`, `focus DIRECTION`,
`resize DIRECTION [N]`, `select-tab N`, `rename-tab NAME`, `kill-session`,
`rename-session NAME`, `detach`, `lock`, `source [FILE]`, `layout save NAME`,
`layout load NAME`, and the ten float verbs (Floats, below): `new-float`,
`toggle-floats`, `show-floats`, `hide-floats`, `move-float`, `resize-float`,
`place-float`, `center-float`, `float-pane` and `embed-pane`. A command line
verb takes `-t TARGET` anywhere after the verb, at most once, except `source`,
which takes none.

- `kill-session` ends the target's session: every pane's program hangs up and
  every client attached to it is told the session ended. Ending the last
  session ends the server, as the last pane's end does.
- `rename-session NAME` renames the target's session; a name the server does
  not allow (empty, holding `/` or a control byte) or one another session
  holds is refused, status 1.
- `detach` sent from a shell detaches every client attached to the target's
  session; the session lives on. At the `:` line it detaches only the client
  that typed it.
- `source [FILE]` reads `warren.toml` again, or FILE (relative to the
  directory `warren` runs in), and applies its settings at once; a refused
  file changes none and is named by line, status 1 (CONFIG.md).
- `lock` acts on the client that typed it, so sent from a shell it is refused:
  `warren: lock: acts on an attached client`.
- `layout save NAME` writes the target's session as a layout file and prints
  its path; `layout load NAME` opens a layout file's tabs after the target
  session's and prints each new tab's id, one a line. NAME is a file in the
  layouts directory (`~/.config/warren/layouts/NAME.toml`), or a word holding
  `/` a file path, relative to the directory `warren` runs in. A refused load
  changes nothing and names the file and line: `warren: layout load: dev line
  6: no such directory: /srv/gone`, status 1. LAYOUT.md has the file and every
  rule.

## Making panes: `-c DIR` and `-- CMD`

`split-right`, `split-down`, `new-tab` and `new-float` take `-c DIR`, the
directory the new pane's program starts in. Without it, a split starts in the
working directory of the pane it splits (its `cwd` in `list --json`), a new tab
in the session's start directory, and a float in its target pane's working
directory. The verbs also take
`-- CMD [ARG...]`, the program it runs (else the configured shell); every word
after `--` is the program's, `-t` and `-c` among them. `new-session` takes
`-c DIR` alone. A relative DIR is read from the directory `warren` was run in.
Each of these verbs, and `new-float`, prints the id of the pane it made
(`p7`) and a newline; `new-session` prints its name.

CMD runs as the words given, with no shell in between: `warren split-right --
vim 'my notes.txt'` gives vim one argument, and `$HOME` in a word stays
`$HOME`. A shell is asked for by name: `warren split-right -- sh -c 'make;
read x'`.

A DIR that is not a directory (`no such directory: DIR`) and a program found
neither at its path nor on the session's `PATH` (`the program did not start:
...`) are refused, status 1, before anything is made: the panes, the focus and
the tabs stay as they were. A program that starts and exits at once ends its
pane as a shell that exits does. `-c` and `--` belong to a shell's words: the
`:` line, which has no shell quoting, does not take them (`new-float -c DIR`
there is refused with `usage: new-float -c: from a shell only`, and the same
for `--`).

A command line verb acts on its target's pane as a key would on the focused
pane, and then leaves the session's focus and its active tab where they were,
except for the verbs whose purpose is to move them: `focus`, `focus-next`,
`zoom`, `select-tab`, `next-tab` and `previous-tab`; and `new-float`, whose
float takes the focus unless `-d` is given. So `warren split-right -t work`
splits `work`'s focused pane and keeps that pane focused, where tmux would
focus the new one.

Other differences from tmux, on purpose: a creating verb always prints the id
it made (tmux prints it only with `-P`), and `-- CMD` runs the words given as
the program's arguments where tmux runs a command through `sh -c`.

`warren --version`, with no other argument, prints `warren` and the package
version on one line and exits 0, before any verb is looked up and without a
server. The version is the one `src/wolf.pkg` names; with any other argument
`--version` is a usage error, status 2.

## Floats

A float is a pane drawn over its tab's tiled panes, in a frame of its own
(SERVER.md, Floats). Ten verbs make, move and put away floats. Each takes
`-t TARGET`, and at the `:` line acts on the focused pane.

| verb | what it does |
|---|---|
| `new-float [-d] [-x COL] [-y ROW] [-w WIDTH] [-h HEIGHT]` | a float in the target's tab (a session's target is its active tab, a tab's that tab, a pane's its tab): the configured shell, in the target pane's directory, at the rect its options give, or the default rect (half the tab area each way with its frame, centred, or 2 columns right and 1 row down from a float already there), on top; prints its id. It takes the focus, and its tab becomes the active tab, unless `-d` is given: then the focused pane keeps the focus, a focused float stays on top, and the active tab does not change. It counts in the session's 32 panes and is refused as a split is |
| `toggle-floats` | shows the tab's floats, or hides them; in a tab with none it makes one, as the prefix's `f` does |
| `show-floats`, `hide-floats` | the toggle's two one-way forms, for a script that must know which way it went. Showing focuses the most recently focused float, hiding the most recently focused tiled pane; in a tab with no floats, nothing changes |
| `move-float DIRECTION [N]` | moves the float N cells (2 columns or 1 row when N is not given), held inside the tab area |
| `resize-float DIRECTION [N]` | moves the float's edge on DIRECTION's side N cells (2 columns or 1 row when N is not given): outward for a positive N, inward for a negative one (`-N`), never below a float's minimum or past the area |
| `place-float COL ROW` | puts the float's top-left corner at column COL and row ROW of the tab area (from 1), at its size; a corner that would put the float past the area is held so that the float lies inside it. A COL or ROW that is not a position (0, a negative number, a share past 100%, a word) is refused, status 2: `usage: place-float COL ROW` |
| `center-float` | centres the float in the tab area, at its size |
| `float-pane` | makes a tiled pane a float at the default rect; a float is left as it is. The tab's last tiled pane is refused |
| `embed-pane` | tiles the float beside the tab's most recently focused tiled pane |

DIRECTION is `left`, `right`, `up` or `down`, as for `focus` and `resize`. N,
COL and ROW are cells, or `N%`, a share of the tab area (from 1% to 100%): its
width for a column or a left or right count, its height for a row or an up or
down count. A share is never less than one cell. Only `resize-float`'s N may be
negative (`-N` or `-N%`); N is never 0.

`zoom` on a float maximises it to the whole tab area, and `zoom` again puts it
back, as the prefix's `z` does; the tab is not zoomed. On a tiled pane `zoom`
zooms the tab as it always has. There is no `maximise-float`.

`move-float`, `resize-float`, `place-float`, `center-float` and `embed-pane`
need a float: aimed at a tiled pane, each is refused with status 1 and
`warren: move-float: not-a-float` (the verb's own name), and nothing changes.
At the `:` line the hint line says `not-a-float`. Float mode's keys (prefix
`m`; SERVER.md) say `no float focused` instead, since a key has no target.

The float verbs act on their target where it is in the tab's stack. Other
command line verbs focus their target for the length of the verb and then put
the focus back, but focusing a float raises it, and a raise would outlast the
verb. So `warren move-float -t p5 right` moves `p5` and leaves it under any
float that was over it.

`new-float`'s `-x COL` and `-y ROW` put its top-left corner, and `-w WIDTH`
and `-h HEIGHT` size it, its frame included in both; an option not given keeps
the default rect's. Each is cells or `N%`, read as `place-float` reads one, so
`warren new-float -x 10% -y 25% -w 50% -h 50%` on an 80x22 tab area makes a
40x11 float at column 8, row 5. A rect past the tab area is held inside it as
`place-float` holds one. Refused, status 2, nothing made, each with its
option's usage (`usage: new-float -x COL: a column from 1, or 1% to 100%`): a
COL or ROW of 0, a WIDTH under 4 columns or a HEIGHT under 3 rows, a share
outside 1% to 100%, a word, a missing value, an option given twice. The four
options also work at the `:` line; `-c DIR` and `-- CMD` work from a shell
only, as for the other verbs that make a pane.

## `send-keys [-t TARGET] [-l] [--] KEY...`

Types into the target pane's program, past the key table: no prefix, no
binding, whatever mode a client is in. Options come only before the first
key, and `--` ends them, so `warren send-keys -t p2 ls -l Enter` types `ls`,
`-l` and Enter.

- A word is a key when it is one of tmux's names, in any case: `Up`, `Down`,
  `Left`, `Right`, `Home`, `End`, `PPage`/`PageUp`/`PgUp`,
  `NPage`/`PageDown`/`PgDn`, `IC`/`Insert`, `DC`/`Delete`, `BSpace`, `Tab`,
  `BTab`, `Enter`, `Escape`, `Space`, `F1` to `F12`, `KP0` to `KP9`, `KP.`,
  `KP/`, `KP*`, `KP-`, `KP+`, `KPEnter`; or one character. Modifiers come
  first: `C-` or `^` (Ctrl), `M-` (Alt), `S-` (Shift, only before the keys
  whose sequences carry it: the cursor keys, Home, End, the page keys,
  Insert, Delete, F1 to F12). Any other word (`Esc`, `F13`, `S-a`, `ls -l`) is
  text, typed a character at a time; `-l` makes every word text.
- Each key is sent as the key would type it in the pane's mode (application
  cursor keys and keypad included), by the path a client's keys take. tmux
  3.4 was measured key by key (`tests/session/send-keys.table`): every
  name agrees but for three, named there and here. Home and End go as xterm
  types them (`ESC [ H`, `ESC [ F`; `ESC O H`, `ESC O F` in application
  cursor mode), where tmux sends `ESC [ 1 ~`, `ESC [ 4 ~`. Keypad Enter
  outside keypad mode is CR, where tmux sends LF. Ctrl with a key that has no
  control byte (C-1, C-3 to C-8, C-0, C-BSpace, C-Enter, C-Escape) is the key
  as typed (the digit, BS, CR, ESC), where tmux sends nothing.
- A send is all or nothing: its bytes fit the pane's 64 KiB input queue, or
  it is refused (status 1) and none are sent. No key at all is a usage error
  (status 2), where tmux succeeds and sends nothing. tmux's `-H`, `-K`, `-M`,
  `-N`, `-R`, `-X`, `-F` and `-c` are refused by name.

## `capture-pane [-t TARGET] [-p] [-e] [-J] [-S LINE] [-E LINE]`

The target pane's rows as text, one line a row with a newline after each.
With `-p` it is printed; without, it goes to the session's register, as
tmux's goes to a paste buffer, and the paste key (prefix `]`) types it.

- Lines: 0 is the first visible row, -1 history's newest row. `-S` defaults
  to 0 and `-S -` is history's first row; `-E` defaults to, and `-E -` is,
  the last visible row. `+N` is N. A line outside clamps to the nearest, and
  an end before the start is swapped, as tmux does. A value that is not a
  line is a usage error (status 2), where tmux takes it as the default. On the
  alternate screen there is no history, where tmux's negative lines still
  reach the main screen's.
- A row's trailing blanks are dropped. With `-e`, a space written in a
  rendition other than the default stays, and each change of rendition is
  written as the whole pen from a reset (`ESC [ 0;… m`), with a reset at a
  line's end; tmux writes each change as it comes, so the bytes differ while
  the cells are the same. With `-J`, rows are joined at a soft wrap and a
  row's written trailing spaces stay; a column a wide character could not use
  does not.
- Flags may be clustered (`-pJ`). A printed capture past the protocol's
  8 MiB, or a kept one past the register's 65,524 bytes, is refused by name
  (status 1). tmux's `-a`, `-A`, `-b`, `-C`, `-N`, `-P`, `-q` and `-T` are
  refused by name.

## Events: `subscribe [-t TARGET] [--initial] [--json] KIND...` and `get [-t TARGET] FIELD...`

`warren subscribe` watches the server (protocol version 2's watch role) and prints one record a line, written and
flushed as each event comes, until the server stops or the target's session ends. KIND is one or more of
`session tab pane focus title cwd bell activity client layout`; `lost` is always printed. With `-t`, only the
session the target selects (a tab or pane target selects the session that holds it), and that session's `ended`
record is printed, whatever KINDs were asked, before `subscribe` exits. With `--initial`, the
sessions, tabs and panes there are (as created), each session's focus, each pane's directory and each title a
program has set come first. A record:

    KIND ID SESSION VALUE

KIND, ID and SESSION are single words, ID and SESSION warren's ids (`sN`, `tN`, `pN`, `cN` for a client) or `-`;
VALUE is the rest of the line and may be empty (then no space follows SESSION), so `read -r kind id session value`
takes it whole.

| KIND | ID | VALUE |
|---|---|---|
| `session` | sN | `created NAME`, `renamed NAME`, `ended NAME` |
| `tab` | tN | `created INDEX NAME`, `renamed INDEX NAME`, `selected INDEX NAME`, `closed` |
| `pane` | pN | `created TAB`, `closed TAB` (by a key or verb), `ended TAB STATUS` (by its program) |
| `focus` | pN | the active tab |
| `title` | pN | the title |
| `cwd` | pN | `SOURCE DIR` (`osc7`, `proc` or `start`) |
| `bell` | pN | the rings since its last `bell` record |
| `activity` | tN | |
| `client` | cN | `attached COLSxROWS`, `detached` |
| `layout` | tN | |
| `lost` | `-` | the closed and ended panes dropped before they were read |
| `ready` | `-` | `initial` after `--initial`'s records, else `now` |

In VALUE a backslash is written `\\`, and every byte below 0x20, 0x7f, both bytes of each C1 control (U+0080 to
U+009F, which some terminals act on) and every byte that is not valid UTF-8 are written `\xNN`; nothing else is
escaped. Read left to right, `\\` is a backslash and `\x` with two hex digits is that byte: that gives the exact
bytes back. `--json` prints one object a line instead, its fields in this order and always present:
`{"schema":1,"kind":…,"what":…,"session":…,"tab":…,"pane":…,"client":…,"number":…,"text":…}`. `what` is the
record's word (`created`, `selected`, `attached` and so on), `""` for a kind with one value; each id is `"sN"`,
`"tN"`, `"pN"`, `"cN"` or `null`; `number` is the event's own: a tab's index, an ended pane's status, a
directory's source (1 `osc7`, 2 `proc`, 3 `start`), a bell's rings, an attached client's columns times 65,536
plus its rows, the records lost, else 0; `text` is a name, a title or a directory, escaped as VALUE is. What stays: the first three fields' places, every KIND and word above, VALUE's forms, the escaping, the
`ready` record and `--json`'s schema 1; a new kind is a new first word, which a script skips. What is not promised:
every intermediate value. Events are state: after any change the latest value is printed, or a `lost` record is.

It exits 0 when the server stops (it says so on standard error), when the target's session ends (after its
`ended` record) or when its output is closed (a reader such as `head` left); 1 when the server went away without
stopping or closed the connection (its reason is printed), when a word is no KIND (decided before any server is
asked, as a KIND the running server does not report is), when the server refused the target, or when the running
server is older and has no events (`warren: subscribe: the running server (VERSION) has no events; restart it with
warren kill-server; saved sessions come back`); 3 with no server; 2 for a usage error. While its output is blocked it reads nothing, and the server keeps
only the latest values for it: it is never waited for.

`warren get` prints one line per FIELD, in the order asked and escaped as VALUE is, from one snapshot of the
server. The target selects a pane (a session's or tab's focused pane); FIELD is one of `list --json`'s pane
fields (`id title cwd cwd_source pid cols rows float`), its tab's (`tab.id tab.name tab.index`) or its session's
(`session.id session.name session.cols session.rows session.clients`). A pane whose program has ended prints an
empty `pid` line. An unknown FIELD is refused, status 1, before anything is printed or any server asked; a target
that leads nowhere is refused as a verb's is (`warren: get: no-such-session: work`, status 1); 3 with no server; 2
for a usage error.

To miss nothing between the two: start `subscribe` first and call `get` only after its `ready` record. A `get`
then reads a state at least as new as every record already printed, and the latest value after any later change
is printed after it. This prints a session's focused pane's title each time it changes
([docs/examples/warren-titlebar](examples/warren-titlebar), which the `titlebar-example` row runs as it is):

```sh
#!/bin/sh
# warren-titlebar: print session work's focused pane's title whenever it changes.
# It exits as warren subscribe does (0 when work or the server ends), its reason on standard error.
focused= seen=
{ warren subscribe -t work --initial focus title; echo "exit $?"; } | while read -r kind id session value; do
    case $kind in
    focus) focused=$id; [ -n "$seen" ] && warren get -t "$id" title ;;
    title) [ "$id" = "$focused" ] && printf '%s\n' "$value" ;;
    ready) seen=1; [ -n "$focused" ] && warren get -t "$focused" title ;;
    exit) exit "$id" ;;
    esac
done
```

A pipeline's status is its last command's, here the loop's, unless the shell has `set -o pipefail`, which not
every `sh` does; so the script sends `subscribe`'s status down the pipe as a last line of its own, `exit N`, which the loop exits with.
`subscribe` has already said why on standard error. (A script that keeps the pipeline's own status exits 0 when
`subscribe` could not start.)

Only the server's own user may subscribe, as for every verb: another user's process, root among them, is closed
before anything it sent is read.

## Saved sessions

Every live session is saved, so that a server that starts again makes it
again. A session's file is `$XDG_STATE_HOME/warren/sessions/NAME.toml`, or
`~/.local/state/warren/sessions/NAME.toml`; the directories are made at
0700 and the file is 0600. It is the session as `layout save` writes it, with
one more table, `[session]`: its name, start directory and size (LAYOUT.md,
Layout files). Screen contents and scrollback are never written.

- **When.** A session is written when its text changes, at most once a
  second, so its file is at most a second behind; and every live session is
  written when the server stops (`kill-server`, TERM or INT) before any
  pane's program hangs up. Each write goes to a temporary name, is synced,
  then renamed, so a file is whole or not there.
- **What removes a file.** Ending the session: `kill-session`, or its last
  pane's exit. A rename moves the file to the new name. A `kill-server`, a
  stop by signal and a crash keep every file.
- **Restore.** A server that starts makes every saved session again before
  its socket is bound, in file-name order, each under its own name at its
  saved size. Every pane starts the configured shell in its saved directory;
  a pane's saved command is not run again, and the next save writes none for
  it. A tab's floats come back too: at their saved cells (held inside the tab
  area when the session is smaller now), in their order, maximised and
  hidden as they were, the focus where it was. Ids are new, and a float's
  index is its place in the saved order. After a crash every saved session
  comes back.
- **What warren prints.** The client that started the server prints what was
  restored, once, on standard error, before it attaches or runs its verb:

  ```
  warren: restored 2 saved sessions: notes, work
  warren: not restored: mail: mail line 16: no such directory: /home/me/gone (kept: /home/me/.local/state/warren/sessions/mail.toml; remove it to discard it)
  ```

  A client that reaches a running server prints nothing. The same lines, each
  after the time in milliseconds, go to `restore.log` beside `sessions` (the
  newest 100 lines), with the first failed write of each session.
- **Discarding one.** `warren kill-session -t NAME` ends a restored session and
  removes its file. A file that cannot be made is kept as it is and tried at
  every start; remove it to discard the session, or put back what it needs
  (its directory, say) to have it made. Removing `NAME.toml` before a start
  discards it too.
- **Turning it off.** `restore = false` in `warren.toml` (CONFIG.md) saves
  nothing and restores nothing; it is the only switch, and files already
  written stay.
- **On PAX.** Saved sessions last one boot. PAX keeps its files in memory
  until it has storage, so after a reboot there is nothing to restore.
  Within a boot, a restart of the server restores them, as everywhere.

## Targets

```
TARGET  = ID | SESSION [ ":" TAB [ "." PANE ] ]
ID      = "s" N | "t" N | "p" N | "%" N
```

- An id is read first. `sN` is a session (its active tab's focused pane),
  `tN` a tab (its focused pane), `pN` a pane; `%N` is a pane too, the form
  `WARREN_PANE` carries. N is written without a leading zero.
- Otherwise the whole text names a session by its exact name. A session's
  name is never an index: sessions are named `1`, `2` and so on by default.
- Otherwise the text is parted at its last `:` into a session's name and a
  tab. The tab is a 1-based index when it is digits alone, else a tab's name.
  A last `.` in the tab parts off a pane only when digits follow it: the
  pane's 1-based index in the tab. The tab's tiled panes come first, in tree
  order (a split's first side before its second); its floats follow, in the
  order the tab made them.
- With no `-t`, a verb run inside a pane acts on that pane (the client sends
  its `WARREN_PANE`). Outside any pane, with exactly one session, it acts on
  that session's focused pane.

A float's index is the order it was made in, not where it is in the stack.
Raising a float (focusing it, or float mode's `o`) moves no index. Take a tab
`work:1` with two tiled panes `p1` and `p2`, and two floats: `p5`, made first,
and `p6`, made next and so drawn on top. `work:1.1` is `p1`, `work:1.2` is
`p2`, `work:1.3` is `p5` and `work:1.4` is `p6`. Focusing `p5` raises it over
`p6`, and `work:1.3` is still `p5`.

The floats in `list --json` come in the order they are drawn, bottom first,
after the tab's tiled panes. That order is the screen's, so after the raise
above it lists `p6` and then `p5`, and each keeps its `index`. The two orders differ on purpose. A target is something a
script holds and uses later, and an index that moved with every raise would
name a different pane after any click. A listing reports what is on the
screen now. A script that needs to follow one float through raises should
use its id.

A target that leads nowhere is refused, status 1, by one of these names:
`no-such-session`, `no-such-tab`, `no-such-pane`, `malformed` (an empty
session, tab or pane part), `ambiguous` (no target, no pane to run in, and
more than one session). Nothing changes.

## Ids

Sessions, tabs and panes each have an id from a counter of their own that
never goes back: a closed pane's, an ended session's or a closed tab's id is
never handed out again while the server runs. Ids are spelled `s1`, `t1`,
`p1`, in one place in the source (`src/cmd/ids.lu`).

## `list --json`, schema 3

One line, the object below, then a newline. Field order is fixed, so two
listings of one state are equal byte for byte.

```json
{"schema":3,"sessions":[
  {"id":"s1","name":"work","cols":80,"rows":24,"clients":1,"active_tab":"t1","tabs":[
    {"id":"t1","name":"","index":1,"focus":"p3","zoomed":false,"panes":[
      {"id":"p1","index":1,"col":1,"row":1,"cols":40,"rows":22,"pid":4201,"title":"sh",
       "cwd":"/home/me/src","cwd_source":"osc7","float":false,"z":0},
      {"id":"p2","index":2,"col":42,"row":1,"cols":39,"rows":22,"pid":4202,"title":"",
       "cwd":"/home/me","cwd_source":"proc","float":false,"z":0},
      {"id":"p3","index":3,"col":22,"row":7,"cols":38,"rows":9,"pid":4210,"title":"",
       "cwd":"/home/me","cwd_source":"start","float":true,"z":1}],"floats_shown":true}]}]}
```

Schema 3 adds two fields to each pane, after `cwd_source`: `float` and `z`;
and one to each tab, after `panes`: `floats_shown`. Schema 2 added `cwd` and
`cwd_source` after `title`. Every field of the schemas before is unchanged, in
name, meaning and order, so a listing with the three new fields taken out is
the schema 2 listing of the same state.

- `sessions` in id order; `tabs` in their order (`index` from 1); `panes`:
  the tab's tiled panes in tree order, then its floats in the order they are
  drawn, bottom first. `index` is the index a target names (from 1): tiled
  panes in tree order, then floats in the order the tab made them.
- `float` says whether the pane is a float. `z` is 0 for a tiled pane and a
  float's place in its tab's stack, from 1 at the bottom. `floats_shown` says
  whether the tab's floats are shown; a tab with none says `true`.
- `cols` and `rows` of a session are its size; `clients` the clients attached.
- A pane's `col` and `row` (from 1) and `cols` and `rows` place it inside the
  tab area, which is the session's size less the bar's two lines. A pane a
  zoomed tab hides has the zero rect: `0, 0, 0, 0`. A float's rect is the
  inside of its frame, and the zero rect while its tab's floats are hidden.
- `pid` is the pid of the pane's program, or `null` when it has ended.
- `cwd` is the pane's working directory, and `cwd_source` where it was learnt.
  `osc7` means the directory the pane's program last reported with OSC 7
  ([TERM](TERM.md)). `proc` means the directory `/proc` names for its program,
  on Linux, from the moment the program has begun until it ends. `start` means the directory its program
  started in (`-c DIR`, a layout file leaf's `cwd`, or the directory of the
  pane it was split from), or its session's start directory once that one is
  gone, used when neither of the others is available. A reported or read
  path is used only while it names a directory that exists, so a shell whose
  directory was removed is listed at `start`. On macOS and PAX there is no
  `proc`.
- Strings keep ordinary UTF-8 as it is. Quotes and backslashes are escaped;
  C0 controls, DEL, and C1 controls (U+0080–U+009F) use lowercase JSON
  `\u00xx` escapes, so no literal control appears inside a string. JSON
  readers still get the original characters.
- A tab's `name` is empty until it is renamed.

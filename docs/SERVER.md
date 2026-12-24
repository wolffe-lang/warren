# Server state machine

This is the server's contract, and `src/server` implements it. Wire bytes
and numbered image rules are in PROTOCOL.md. The server owns one event
loop, every pty master, every emulator/grid, layout/session state, accepted
sockets, their bounded queues, child handles and the readiness set. The
client alone owns its terminal; the server never writes to it. No helper
process or server thread is part of v1.

## 1. The wait surface, the pins, and the limits

The server is built at wolf 0.2.46 with wolf-std `20e8daba`
(`wolf-toolchain.toml`). That standard library serves the one wait this
loop needs: `poll.open`, `poll.add_file(mut w, master, poll.READ)`,
`poll.add_listener(mut w, listener)`, `poll.add_socket(mut w, client, interest)`,
`poll.modify`, `poll.remove`, `poll.wait(mut w, meanings, deadline_ms)` and
`poll.close`, over pseudo-terminal masters, the listener, client sockets
(READ and WRITE) and listened signals together, answering every ready entry
once with the signal meaning beside them. Ready entries carry `key` and
`facts` (`READ=1`, `WRITE=2`, `HANGUP=4`, `ERROR=8`). Keys are reused, so a
returned batch is routed through a snapshot of key-to-owner generations: an
event taken for an earlier owner of a key is discarded.

Each dependency is held by a row in `tests/deps/`, run natively and on the
checked machine on Linux and macOS and natively on PAX under QEMU (lupin
refuses each host call by name): `one_wait` (the whole set in one wait, a
signal beside the entries, a deadline never early, a hung-up master),
`partial_write` (`net.write_some` takes a prefix and answers busy; 4096 bytes
on PAX), `start_lock` (an exclusive `fs.lock`, a taken path, a stale dial),
`peer_cred` (`unix.peer_credentials`; on PAX, as the super-user, a second uid
is refused a socket inside a 0700 directory) and `daemon` (a server started
by fork and a new session outlives its starter). `src/vt_api_test.lu` holds
the emulator surface the server reads.

**Admission limits** (`src/server/limits.lu`, each a named constant):

| Limit | Value | What happens past it |
|---|---|---|
| sessions | 16 | REFUSE resource-limit (7) |
| panes in a session, across its tabs | 32 | the split, new tab or layout load is refused, named on the client's hint line or on standard error |
| connections, every phase | 32 | the listener leaves the readiness set; dials wait in the backlog |
| connections before HELLO | 4 | the same |
| history per pane | 2 MiB | the oldest lines go |
| projected memory | 512 MiB | REFUSE resource-limit (7); a split or new tab is refused by name |

The projection counts every pane slot at its measured cost (six times its
history cap, both screens at its size, 1 MiB of fixed buffers; a free slot
keeps its emulator and is counted too) and the program words it was started
with (`-- CMD` or a layout file's `command`, each word and a NUL; none for
the shell), and each connection (one physical
frame's receive buffer, a paste assembly, the 256 KiB event queue, a 4 KiB
allowance for two fixed tab-hit maps, and, when attached, one worst-case image,
a 64-byte-a-cell shadow of what its client holds, its scroll window and that
window's scratch at the same cost a cell, and its session's 65524-byte
register, counted for every attached client as an upper bound). wolf frees
memory only a whole region at a time, and the server's slots live as long as
it does, so a connection's buffers are emptied at close and kept for the
slot's next connection, never given back. The projection therefore counts a
live connection at its share or at what its slot retains, the larger, and a
closed slot at what it retains. A REPLY too large for its connection's 256 KiB
share is sent from one server-wide reply buffer, one reply at a time, which
grows in place to the largest reply sent (at most 8 MiB and its fragment
headers) and is counted at that size from then on.

A pane's history ring is reserved at the cap when the pane's first line goes
into history, in the ring's own storage, and written as history arrives
(warren#67). Pages the ring has not reached are never touched, so a pane is
resident only as far as its history has reached: a pane with no history yet
costs what a pane with no ring does, and a filled ring costs one cap. The
figures below are measured ranges, not bounds (the `ring-resident-rows` step
holds the bounds). They come from the recorded takes (six runs of three on
Linux, two on macOS) and, on Linux, three passes of the whole gate, at the
2 MiB cap:
- A new pane costs 1.1 to 1.8 MB on Linux and 0.49 MB on macOS. That is
  what it costs at cap 0 within the runs' spread: its screens, and what the
  first pane in a process pays once (the emulator's code and first
  allocations).
- A filled ring adds 1.9 to 2.6 MB on Linux and 2.36 to 2.39 MB on macOS;
  at an 8 MiB cap, 8.4 to 8.7 MB on Linux and 8.65 MB on macOS.
- N panes' rings cost the history they hold, rounded to pages. 32 panes,
  each fed 2,300 lines (264,132 bytes of history each), grow 8.1 to 8.7 MB
  on Linux against 8.52 MB written, and 8.96 to 9.01 MB on macOS against
  8.91 MB. 32 idle panes grow nothing beyond the runs' noise.

A first resize has a cost of its own, the blocks it allocates, the same
whatever the cap: 1.4 to 2.0 MB on Linux and 1.92 to 1.97 MB on macOS
(measured ranges). While
the ring was made whole when a pane was made, Linux's and macOS 15's
allocators hid that cost under the peak the ring's creation set, and macOS
26's did not (warren#88). A ring reserved at its first record sets no such
peak. A resize row above cap 0 is still held to at least the resize row's
bound at cap 0: the first resize costs the same at every cap, and whether a
cap's peak shows that cost is the allocator's, so an allocator that hides it
can lower a reading but does not set the bound.

The projection is six times the cap, the screens and 1 MiB (13.2 MiB at
80x24). It is kept as it was: it counts every pane's ring filled. It is
above a filled ring over an empty process by 3.4 to 3.7 times on Linux and
4.7 to 4.8 times on macOS (measured ranges). The `ring-resident-rows` step measures each stage
on each host, holds it to the takes recorded in
`tests/vt/ring-resident-takes.json`, and holds the projection at or above a
filled ring.

Each row holds the least of its takes on both sides of its subtraction: a host
may peak a few pages higher in one take (hosted macOS runners did, by 8 to 11
pages, in one take of three now and then), and that is not the pane's cost.
macOS (arm64) peaks are whole 16 KiB pages and, in all but such a take, the
same to the byte from run to run. While the ring was made whole, one run in
four at an 8 MiB cap peaked a whole cap higher there. The same program
allocates in the same order every run, so that difference was the system's,
not the program's. In six takes with the ring reserved at its first record, a
filled 8 MiB ring read 8.65 to 8.85 MB, and the macOS rows still measure that
cap and do not hold it.

The cap stays 2 MiB a pane. A larger one would now cost only the panes whose
history reaches it, but the projection would still count it six times over
for every pane. Across three passes of the Linux gate with the 2 MiB cap
(measured ranges, not bounds), a server's resident size is 4.9 to 6.0 MiB at
start, 8.1 to 8.4 MiB with one 80x24 session and its client, and 1.2 MiB
more for a second (`MEASURE server-rss`).
It stays flat over 10,000 keystrokes beside a flooding pane whose ring has
filled, and over 200 splits and closes (pane slots are reused, never
dropped). Each tab of one idle pane (`/bin/cat` at 80x22) adds about 0.5 MiB:
7.9 to 8.9 MiB with one tab, 11.5 to 12.4 MiB with 8 and 23.4 to 24.3 MiB
with 32 (`MEASURE pane-cost-tabs`). The row holds the per-pane cost under the
projection's screens and fixed buffers, 1.21 MiB a pane.

A float costs one of two amounts on Linux, and nothing in between. Each of 31
floats beside one tiled pane adds about 350 KiB or about 440 KiB (435 to 444
KiB in every take of the higher one, on two pool blocks and hosted) (`MEASURE
float-cost-bound`). What the
floats hold is the same either way: live heap bytes at 32 floats differ by
under 0.1%. The difference is residency: where the heap's layout puts the
runtime's partly used 64 KiB blocks, either on fresh pages that are never
touched or on pages already dirtied, together with free pages that stay
resident. A few hundred bytes allocated anywhere before the floats can move a
server from one state to the other, and the higher state is the one most
startups land in. `float-cost-bound` holds a float under 470 KiB, over the
higher state, so it catches a float that holds much more. It cannot catch a
quarter more from the lower state; that is a bound on live bytes, not on
resident size.

`float-live-bound` is that bound. With the live-bytes counter
(`tools/vt/live_bytes.c`) preloaded into the server, each of 31 floats beside
one tiled pane holds 412,621 bytes of live heap, the same in every take, and
within 0.5% of that in either state (`MEASURE float-live-bound`). The row
holds a float under 433,253 bytes, that figure plus 5%. In the lower state a
float holds more live than it costs resident: part of what it holds is never
touched, so never resident.

What the counter sees: every block asked for through malloc, calloc,
realloc, posix_memalign, aligned_alloc, memalign and valloc, at its usable
size, less each block freed. These are all the allocation entries warren
imports on Linux. Apart, it counts the anonymous memory the server maps
itself with mmap or mmap64: its runtime's signal stacks, 64 KiB, the same at
1 float and at 32. What it does not see: thread stacks, which glibc maps
inside pthread_create; glibc's own bookkeeping; and what the kernel holds for
the server, such as page tables and the ptys' buffers. The gate's
`live-bytes-counter` step checks the counter on its own. Two threads allocate
known blocks through each entry, and the counter must read them back, then
the start again once they are freed, and must count a mapping and its unmap.
The counter is for Linux with glibc only.

A reused slot keeps nothing of the pane before it. The next pane takes the
first free slot. Its emulator is reset as a new one (`vt.reuse`): a full
reset, the window title and the reported directory forgotten (a reset inside
a live pane keeps both, as they are the program's), a resize, and nothing left
pending. Its identity, program and queue are set anew when it is spawned. A
drag selection names its pane by id, and ends when its slot holds another
pane. Only counters carry over: the emulator's damage ticks, the scalars its
per-glyph path wrote (read by rows), and the turn of the pane's last read
(`read_turn`, read only to count prompt frames, and set by the new program's
first read). `tests/vt/reuse-fields.table` names what a reuse does to every
field of `Pane` and `Vt`, and a field added without a line there fails the
`reuse-fields` step by name. `vt-reuse-equals-new` holds a reused pane to a new
one after every kind of stream.

**On PAX**, a server takes three thread slots (its main thread and two the
runtime starts for signals and children; measured under QEMU), and every wolf
program inside a pane takes two. The machine's table held 64 slots when this
was measured (pax#354); pax#361 raised it to 1,024, so slots no longer bind a
session there: memory per process does. A Unix stream holds 4096 bytes in each direction, so a
repaint always spans several writes, and a client takes those bytes a wake
at a time: a pane that writes events (clipboard writes, bells) as fast as
it can outruns every client there, and each is detached as too slow (the
too-slow row was red on PAX). A title is state, not an event (one TITLE
waits in a client's queue at most), so a title flood no longer detaches a
client; neither this nor the stream's size was measured on PAX again for
this version. An installed PAX keeps pid 1 at a console logout and hangs
up only the session that ended. The server leads a session of its own, so it
goes on: the console row L1 (`tests/pax/login_rows.py`) finds the console's
session, with its output, after a logout and a new login, on an installed PAX
image under QEMU. L1 goes red when the server is left in the login's session
instead, because the logout then ends it.

## 2. One turn

Use `signal.listen` for child exit and termination; ignore hangup in the
server's own detached session. Read monotonic time (`time.monotonic_ns`) and
compute a relative millisecond deadline by ceiling the remaining interval;
0 looks without parking and -1 waits forever. Never pass an absolute time
as `deadline_ms`. Timer decisions still compare the monotonic clock after
the wait, which may return early for a ready entry.

Wait once. Handle the returned signal first (reap every completed child),
then ready masters, connected sockets, the listener, and expired timers.
Within each class use stable owner-id order, rotating the first owner each
turn. Serve each handle at most 64 KiB of reads, 64 KiB of writes and 64 KiB
of already-buffered parsing per turn. Socket reads/writes and accepts must
have bounded nonblocking APIs; accept only a bounded batch, and apply the
connection-memory admission limit before registering a peer. Remaining
work schedules a zero-deadline turn. No phase may run an unbounded drain
loop while a descriptor remains ready. At most one wait blocks a turn.

Enable WRITE with `poll.modify` only when an output/input queue is nonempty;
restore READ when it drains. A draining connection (one sending its last
message) is written at most 8 KiB at a time (`DRAIN_WRITE`) and closed two
seconds after its last write that made progress (`DRAIN_MS`), so its peer's
reading is what lets each write through: on Linux, where the kernel reports
a Unix socket writable only once its peer's unread bytes, counted in whole
kernel buffers, are at most a quarter of the send buffer, a peer that reads
8 KiB in every two seconds is never closed; on macOS, with 8 KiB of send
space writable again at 2 KiB free, one that reads 2 KiB. A 64 KiB write is
two such buffers on Linux and needed 36,544 bytes read before the next. The
`reply-reader-over` and `reply-reader-under` session rows read a little over
and a little under each host's floor. For ptys, use `fs.read_chunk` and
`fs.write_some`, never UTF-8-decoding reads (partial characters are normal).
Only consume the count a write returns. `busy` leaves the offset unchanged;
EOF/read error closes or advances that owner, not the loop. Socket M2 must
serve the same offset algorithm. Do not cast socket-table numbers into
`fs.File`: the two runtime tables number independently.

A read that returns less than it asked for, and less than the master's
buffer (the largest read the master has given, counted from 1 KiB), drains
the master; a read that fills either leaves the pane streaming, since its
writer may be blocked behind a full buffer. When every shown pane of a
session has drained its master, the session's damage becomes a frame in that
turn. While one is still streaming, damage becomes a frame when at least
8 ms old or the panes are quiet for 2 ms. A client gets at most one frame
every 8 ms and has one image outstanding (`src/server/pacing.lu`). On a
clock that moves in 10 ms ticks, as PAX's does, a 2 ms wait lasts one or two
ticks, so an echo waits for no timer at all. Synchronized output waits at
most 150 ms before forced publication. Use monotonic deadlines for those,
HELLO's 5 s, drain's 2 s, closing pane's 3 s, stopping server's 5 s, the
clock-bar tick and save debounce. No deadline requires a timer descriptor.
A hot master cannot prevent the socket phase or expired timers running.

## 3. Connection table

Each connection owns a socket, a readiness key/generation, one physical
receive buffer, one bounded logical assembly, a parser offset, bounded event
output and at most one image output, their write offset, sequencing state,
and the absolute deadline for its current timed state. State transitions
are transactional: validate first, then mutate session state.

| State | Event | Actions | Next |
|---|---|---|---|
| accepted | 5 s without a complete HELLO | unregister, close, empty buffers (kept for the slot) | closed |
| accepted | non-HELLO or bad magic | close silently | closed |
| accepted | no version overlap | enqueue bootstrap REFUSE version | draining |
| accepted | wrong uid, or credentials that cannot be read (any role) | close silently | closed |
| accepted | malformed supported HELLO | close silently | closed |
| accepted | missing target without create | REFUSE no-session | draining |
| accepted | read-only option | REFUSE read-only | draining |
| accepted | attach below 20x6 | WELCOME then BYE too-small; do not create a session | draining |
| accepted | valid attach | create only if needed; WELCOME; register membership; recompute size; force full image | attached |
| accepted | valid command role | WELCOME; do not enter any size set | commanding |
| attached | KEY/MOUSE/PASTE/FOCUS/INPUT | route according to current bindings/modes and queue caps | attached |
| attached | RESIZE below minimum | remove membership; recompute; BYE too-small | draining |
| attached | valid RESIZE | update membership size; recompute ptys/grids; force full after outstanding ACK | attached |
| attached | REDRAW | force full after outstanding ACK; do not reset seq | attached |
| attached | ACK outstanding seq | release immutable image; compose pending damage when pacing permits | attached |
| attached | stale ACK <= last acknowledged | ignore, release nothing | attached |
| attached | future/unsent ACK | protocol-error if safely writable; remove membership | draining or closed |
| attached | DETACH or detach binding | remove membership; recompute; BYE detached | draining |
| attached | EOF/read/write error | remove membership; recompute; unregister/close | closed |
| attached | non-image output >256 KiB | remove membership; BYE too-slow if safe else close | draining or closed |
| attached | session ends | remove membership; BYE session-ended | draining |
| commanding | one COMMAND | bounded dispatch; one logical REPLY, possibly fragmented | draining |
| commanding | anything else except PING | BYE protocol-error if safe | draining or closed |
| attached/commanding | PING outside a fragment chain | enqueue PONG, subject to queue cap | same |
| attached/commanding | wrong-role, duplicate HELLO, malformed message/fragment chain | protocol-error if safe; remove membership | draining or closed |
| draining | writable | finish queued bytes without interleaving; ignore further input | draining |
| draining | queue empty or 2 s without a write that made progress, EOF or write error | unregister, close, empty buffers (kept for the slot) | closed |
| closed | any stale ready event | discard by generation | closed |

No BYE can interrupt a partly transmitted physical frame or logical fragment
chain. If there is no room/time to finish the current message and append a
terminal message, close immediately. Event-output overflow must not try to
append an oversized BYE to the same overflowing queue. WELCOME ordering
and the drain deadline hold even for too-small clients.

The credential check fails closed: a peer whose credentials the server
cannot read is closed as a peer of another user is, before its HELLO is
used and whatever its role, with `a peer whose credentials could not be
read` in the trace. The 0700 runtime directory stays the first wall. The
rows stand in for a failed read with `WARREN_PEER_CREDENTIALS=unreadable`,
read once at start, which can only make the read fail
(`credentials-unread-attach`, `credentials-unread-command`).

The session size is the minimum columns and independently minimum rows of
attached members. A changed size resizes each pane through layout,
`term.set_size`, emulator resize/reflow and full-image invalidation for all
members. No members means keep the previous size. Membership leaves exactly
once upon transition out of attached, not again when a draining socket
closes. Commanding/draining/accepted sockets never participate. If an
outstanding image has an old size, finish/ACK it, then send a new full image
with the next connection-wide seq. Force-full is a flag, not another queued
image. A peer without ACK holds only its own one image, never another
client's progress.

## 4. Pane table

A pane owns its master, readiness key/generation, child handle and status,
emulator, screen damage, capped scrollback, 64 KiB input queue plus offset,
and at most one closing deadline. The parent's slave copy is closed as soon
as child startup completes; retaining it prevents EOF. The child inherits
only intended descriptors. A wolf process takes two of PAX's thread slots
and memory of its own: do not launch helpers or threads for relaying, timers
or reaping.

| State | Event | Actions | Next |
|---|---|---|---|
| starting | pty and session child ready | set master nonblocking; close parent's slave; register READ | running |
| starting | either startup step fails | close every acquired descriptor, retain/reap any started child; display error cells | dead |
| running | master READ | read <=64 KiB; feed raw bytes; queue emulator answers; record title/bell/clipboard events; damage cells | running |
| running | master WRITE with input pending | one bounded partial write; advance only its count; busy keeps suffix | running |
| running | child exit | nonblocking reap; record status; keep master until its remaining output ends | running or exited |
| running | EOF or terminal master error | retain all prior bytes; unregister/close master; record terminal end; do not read after EOF | exited |
| running | close binding/command | remove the pane from the layout; unregister, close master (its program hears the hangup); move the child to the reap registry; the slot is free at once | gone |
| exited | remaining output consumed | remove pane; empty tab closes; empty session ends; keep unreaped child tracked | gone |
| dead | key acknowledging failure | remove error pane; empty-session rules apply | gone |
| gone | late child exit | reap through retained registry, no owner resurrection | gone |

The draft's child-exit and master-end ordering must not cause a second
blocking read: after a read reports eof/io, it is ended. On Linux a master
whose slaves closed commonly reports `io` (EIO), on macOS `eof`; the next
implementation's host rows must assert this explicitly. Fatal read errors
also remove that master and surface an error, never busy-spin on READ.
A vanished pane may still have a child to reap: layout ownership and process
ownership end at different times. A closed pane leaves the screen at once, as
tmux's does; its child stays in the reap registry, never signalled, until it
ends or the server stops. Closing the master is the only way the
server asks a program to end; the server never sends it a signal. In
particular Ctrl-C is input byte 03 to the pty, not a signal API call. A child
that ignores hangup can outlive pane removal; show/report this limitation,
never silently add a kill fallback.

Start with `term.open_pty`, `process.command`, argument/environment setup,
`process.set_stdin`, `set_stdout`, `set_stderr`, and
`process.start_session` with the pty slave. Startup must reset signal
ignore/blocked state and inherit no unrelated masters or sockets; this is
an end-to-end row, not inferred from the function name. The pane's child
resets every meaning the runtime names and every real-time signal by its
host number. The C library's own numbers (glibc's 32 and 33) the runtime
refuses to reset (wolf-lang#1116): one the server inherited ignored stays
ignored in its panes. A hosted CI runner starts its jobs with 32 ignored;
the row names such a signal (`MEASURE pane-inherits-unresettable`) and is
red for any other. Reap using
`process.poll()` until `Change.changed` is false. A reported ended child is
already reaped and its runtime handle closed; match `Change.child.slot` to
the saved owner and retire that handle without calling `wait_status` again
(it would return `io`). A stopped child remains live and must not be marked
exited. Never use a blocking wait for an active child. The next lane must
verify these actual signatures and status accessors at its new pin.
Environment is the session's with TERM=xterm-256color, COLORTERM=truecolor,
TERM_PROGRAM=warren, TERM_PROGRAM_VERSION, WARREN and WARREN_PANE set;
remove other multiplexer markers and LINES/COLUMNS, as TERM.md specifies.

## 5. Server table

| State | Event | Actions | Next |
|---|---|---|---|
| starting | runtime directory missing | create mode 0700, verify owner and mode without following untrusted replacement | starting |
| starting | wrong owner/open permissions/unsafe path | named refusal, release owned resources, exit 1 | exited |
| starting | atomic start lock unavailable | named refusal; do not remove a possible live server's path | exited |
| starting | lock held by another starter | exit 0, let the client retry boundedly | exited |
| starting | connect to path succeeds | release own lock, exit 0 | exited |
| starting | proven stale path | unlink only owned stale socket, bind/listen, set mode 0600, open readiness set; learn the host name once (below) | running |
| starting | any acquired-resource failure | close/unlink only what this attempt created; release lock | exited |
| running | listener READ | accept bounded batch; apply admission budget; register accepted peers and 5 s deadlines | running |
| running | connection/master/child event | tables above | running |
| running | child signal | poll/reap every tracked completed child without waiting on live children | running |
| running | terminate/kill-server or final session ends | write every live session's saved file; stop accepts; BYE server-stopping if safe; close masters; set 5 s deadline | stopping |
| running | hangup | ignored (own detached session) | running |
| running | deadline | pace frames, clock tick, the saving pass (at most once a second, while something may have changed), connection/pane timeouts | running |
| running | fatal wait error | stop accepts; best-effort cleanup as above; report failure | stopping |
| stopping | readiness/deadline | drain clients/reap boundedly; no new sessions | stopping |
| stopping | all queues empty and children reaped, or 5 s elapsed | close remaining sockets/master handles; close waiter; remove only owned path/lock; exit | exited |

The host name a pane's OSC 7 report may name ([TERM](TERM.md)) is learnt once
at start: on Linux by reading `/proc/sys/kernel/hostname`; elsewhere by running
`/bin/hostname` by its path, with no shell, waiting at most one second
(`HOST_NAME_WAIT_MS`) and reading at most 256 bytes; a first line longer than
255 bytes is no name. A program still running at the end of the wait is
killed and reaped. With no name, panes take only an
empty host and `localhost`. `WARREN_HOST_NAME_PROGRAM` names a stand-in for
either source, for the rows that hold the failure path.

A server and its clients meet in one runtime directory, the socket being its
`default`. It is the first of:
1. `WARREN_RUNTIME_DIR`;
2. `$XDG_RUNTIME_DIR/warren`;
3. `/run/user/UID/warren`, when `/run/user/UID` is a directory, not a link,
   the user's own, with no group or other bits;
4. `/tmp/warren-UID`.

The third is for a host where a login sets `XDG_RUNTIME_DIR` and an ssh
session does not, as on an installed PAX, whose ssh server sets one text for
every account. There the console's client and a client over ssh would
otherwise reach two servers. warren never makes `/run/user/UID`. A missing or
open one is passed over for the fourth. The rows stand directories of their
own for `/run/user` (`WARREN_RUN_USER_ROOT`) and for `/tmp`
(`WARREN_TMP_ROOT`), as they stand one for the whole choice with
`WARREN_RUNTIME_DIR`, so no row reads the real `/run/user` or makes the real
`/tmp/warren-UID`.

Stale-path replacement requires an exclusive atomic start lock. A failed
connect alone is not permission to unlink somebody else's live/listening
socket. The repository's older std pin does not establish an atomic locking
primitive; W2 must verify one or obtain it as a dependency. A plain
exists-then-create test is not a lock. Runtime-directory and logout behavior
on PAX is measured on PAX, not inferred from Linux: a console client and a
client over ssh meet in one server (`tests/pax/burrow_rows.py`), and the
console's server outlives its logout (L1, `tests/pax/login_rows.py`). No state
file may contain screen/scrollback secrets; v1 saves
only layout and working-directory metadata, not running programs.

Saved sessions (CLI.md, Saved sessions). A server takes the start lock, makes
every saved session again (as `new-session -l` makes one, floats included:
LAYOUT.md, Loading), writes `last-restore` (after the starting client's
token, `WARREN_START_TOKEN`, which it then drops from its environment) and
appends to `restore.log`, and only then binds its socket: a client that dials
finds the sessions made, and the client that started it prints what was
restored. While running, a pane's output, a client's message or a child's end
marks that something may have changed; at most once a second (`SAVE_MS`) the
turn composes each live session's saved text and writes the ones whose text
(by a hash and its length) differs from the last write. A stop writes every
live session before it closes any master. A session's file goes when it ends
or is renamed.

## 6. Client terminal exit obligations

The client saves terminal mode and registers `term.restore_at_exit` before
switching raw. Track acquisition flags so partial setup unwinds only what
was actually enabled. On normal detach, BYE of every code, REFUSE, malformed
message, server EOF, socket read/write failure, terminal input EOF, terminal
output failure, startup failure and a catchable termination signal: stop
input; disable mouse/focus/bracketed-paste modes enabled by this client;
reset rendition and cursor shape/visibility; leave its alternate screen;
restore exact saved termios; close owned descriptors. On suspend, restore
before suspension and reenter/repaint on continuation; do not pretend this
is covered until the signal/terminal row exists. Error-reporting output is
after restore when possible. A terminal that is no longer writable can only
have restoration attempted and the failure surfaced.

SIGKILL and machine/process crashes cannot execute cleanup. The server has
no terminal descriptor to restore for a killed client: raw-mode restoration
on those paths is explicitly not promised. PAX's raw-mode probe measured
that a SIGKILLed client leaves its terminal raw. Catchable exits must be
held by saved/read-back termios and emulator screen-mode rows, not merely
by asserting that a cleanup function was called.

## 7. Pure models and implementation rows

`proto.AckState` is the small pure stop-and-wait model: consecutive sends,
exact ACK, ignored stale ACK, no seq reuse after image reset. The codec's
assembly model checks same-type fragment chains and aggregate bounds.
`server_model.transition(Connection, event) -> Step` is the small pure
connection-table model. It allocates no resources and executes no actions;
`Step` carries next phase, membership, an action mask and a valid flag.
The codec test module drives its branches alongside native, checked and
lupin protocol rows. Phases are 0 accepted, 1 attached, 2 commanding,
3 draining, 4 closed. Membership must equal (phase == attached), and every
transition out of attached clears it once.

Classified events (after wire/policy checks): 0 HELLO deadline, 1 bad first
frame/magic, 2 version mismatch, 3 wrong uid, 4 no-session, 5 small attach,
6 valid attach, 7 command HELLO, 8 input event, 9 valid resize, 10 exact ACK,
11 redraw, 12 detach, 13 EOF/read/write failure, 14 output overflow,
15 session ended, 16 COMMAND, 17 PING, 18 malformed/wrong-role,
19 writable, 20 queue drained, 21 drain deadline, 22 small resize,
23 read-only refusal, 24 future ACK, 25 stale ACK, 26 error while a partial
message makes BYE unsafe. Network messages must not fabricate timer events.

Action bits: 1 unregister/close/free, 2 REFUSE, 4 WELCOME, 8 join membership,
16 recompute size after a membership change or resize, 32 force-full,
64 route input, 128 BYE, 256 REPLY, 512 PONG, 1024 release acknowledged image,
2048 flush bounded output, 4096 consider paced damage, 8192 ignore. A force
full action sets a flag, not a second outstanding image. REFUSE/BYE reason
selection and actual resources stay in the event dispatcher, not this model.

The transitions are exercised through the real event dispatcher by the session
rows (`src/session_rows.lu`): a scripted client, itself wolf so that PAX runs
it too, drives a real server over its socket. Each row starts its own server
in its own runtime directory with a lifetime bound and stops it with
`kill-server`. They cover HELLO split at every byte, a bad first frame and bad
magic (closed silently), the version, no-session and read-only refusals, a
too-small attach (WELCOME then BYE, no session created), the HELLO deadline,
stale and future ACKs, a message inside a paste's fragment chain, two client
sizes converging to their minima and back, a client that never ACKs beside an
active one, detach by the prefix binding and by DETACH, Ctrl-C as the byte 03,
the last session ending the server, the command role, a second server meeting
the start lock, a pane's last output reaching its client before the session
ends (a client still owing its ACK gets the last image after that ACK, then
BYE session-ended, or the BYE alone at the closing deadline), a program that
outlives its pane being reaped, a pane's program starting with no signal
ignored or blocked and no inherited descriptor, the server's thread count, the
pre-HELLO, connection, session and memory limits (the memory row lowers the
budget through `WARREN_MEMORY_BUDGET`, which the server takes only below its
own), a resize while an image is outstanding, a client too slow for its events
beside one that keeps up, a keystroke's delay beside a flooding pane, a
flat resident size over 10,000 keystrokes, the trace's closes (below),
20 echoes each composed in the turn that read it (`prompt-frame`), and an echo
just after the minute, from a client that still owes the ACK for whatever the
minute sent, composed in the turn that read it (`prompt-frame-minute`, which
waits for the next minute). Both attach a column narrower than the clock's
width, so the minute's redraw of line one sends them nothing.
`src/compose_rows.lu` holds every
composed image, applied by the client's applier, to the emulator's stored
cells, and holds the event queue's cap to the bytes a client has yet to take
(a small socket under a steady pane never empties the queue, and must not
count what it sent).

With `WARREN_TRACE` set, the server writes a trace to its standard error, and
every close of a connection names its cause there, including the closes that
send the peer nothing: `conn N closed: CAUSE`, where the cause is the message
it drained to (`REPLY sent`, `BYE 1 sent`, `REFUSE 2 sent`), the peer's end
(`end of input (closed)`), a failed write (`write failed: closed`), a first
message that is not a HELLO, a HELLO that cannot be read or is malformed, a
peer of another user or one whose credentials could not be read, a deadline
that passed (naming the phase), a message
that could not be queued, or the server stopping. A `new` at a terminal is two
connections: the command that makes the session (`REPLY sent`), then the
attach. Just before each close, `conn N wrote B bytes in W writes over T
turns` counts the connection's write calls, the bytes they took and the
server's turns while it was open. The `close-causes` session row drives the
ordinary closes, a first message that is not a HELLO, and a client gone before
its WELCOME is written, and fails on any close in the trace that names no
cause. Each frame is traced
as `frame conn N seq S turn T read-turn R`, where R is the last turn that read
output from a shown pane of the session, and the server's last line counts
the frames composed in the turn that read their output.

On PAX a pane ends when its program ends, not when the program closes its
terminal: the late-child row measures the session's end about a second after
the command there (the program's lifetime) and the server's exit right after
it, where Linux ends the session at once and the server a second
later. Either way the server does not end before the program does.

A command connection's COMMAND is read through the verb table in
[CLI](CLI.md): `kill-server`, `list-sessions`, `new-session [-c DIR] [NAME]`,
`list --json` and every command the `:` line takes. A verb the table does
not hold (tmux's `split-window`, for one) replies status 2 with the command
line's own `unknown command: NAME`. `new-session` makes a detached session at
the command HELLO's size (80x24 when both are zero), working directory (or
`-c DIR`) and environment, and replies status 0 with the name on standard output. Without a
NAME it takes the lowest positive number no live session is named; an empty
NAME is a name, and is refused. A name already in use, a size below 20x6 and a
name that is not allowed reply status 1 with the reason;
a slot made between turns delays the reply by a turn, as it does a HELLO. A
`kill-session` that ends the last session has its REPLY queued before the
server stops, as `kill-server`'s is. A
pane whose program does not start is refused (REFUSE invalid-request, with the
reason) rather than shown as an error pane.

Session names are compared as bytes: no case folding and no Unicode
normalization, so two spellings of one word are two sessions. A name may hold
any bytes but `/` and the control bytes 00-1f and 7f, and may not be empty.
`new-session` refuses any other name with status 1, and an attaching HELLO
that would create a session under one gets REFUSE invalid-request; an attach
to such a name finds no session.

## 8. Panes, tabs and the frame

A session holds a layout (`src/layout`, LAYOUT.md): tabs, each a split tree
whose leaves name panes by id. Pane ids are the server's, from 1, never reused
while it runs; a pane's program reads its own as `WARREN_PANE`. The server's
pane table holds every pane of every session in reusable slots: a slot keeps
its emulator when its pane goes, and the next pane takes it after a full reset
and a resize. A slot (and its emulator) that does not exist yet is made
between turns, outside the turn's region, and the key that asked for it is
taken again on the next turn, which follows at once; the client's later input
waits behind it. Every layout operation runs inside the turn: the layout keeps
nothing of the turn's region (tabs are added, removed and renamed in place,
`src/layout_region_test.lu`).

**Sizes.** The tab area is the session's size less the bar's two lines. After
every layout operation and every change of the session's size, each pane whose
rect is not empty, in every tab, is given its rect's size: the emulator first,
then the terminal, so that the program's redraw after its window change lands
in an emulator already at the new size. A pane hidden by a small area, or by
another pane's zoom, keeps its last size and is resized when it shows again.
A zoomed pane takes the whole area. A split's new pane starts at its rect, in
the working directory of the pane it splits, with the session's environment.
That directory is the one the pane's program last reported with OSC 7 while it
names a directory, else the one `/proc` names for its live program, else the
session's start directory ([TERM](TERM.md), [CLI](CLI.md)). A new tab's pane
starts in the session's start directory. One function (`new_pane_dir`) makes
this choice.

**Keys and modes.** Every KEY goes through the key table (`src/config/keys.lu`)
in the client's own mode; modes are per client, focus is per session. Normal
mode takes the prefix (Ctrl-Space) and four Alt quick keys:

| key | operation |
|---|---|
| `Alt+\` | split side by side, with a vertical divider |
| `Alt+\|` (`Alt+Shift+\`) | stack panes, with a horizontal divider |
| `Alt+t` or `Alt+T` | new tab |
| `Alt+w` or `Alt+W` | close the focused pane, closing its tab when empty; ask before the session's final pane closes |

Ctrl+t and Ctrl+w belong to the programs inside. The prefix hints reveal the
quick keys as `M-` chords alongside the prefix table; those quick keys also
work after the prefix. Idle still shows only `C-Space prefix`. Locked mode
passes the Alt keys through, as it does every key except its unlock key.
Other sticky modes retain their own bindings. After the prefix, one key of
its table:

| key | operation |
|---|---|
| `\|` / `-` | split the focused pane side by side / one above the other; the new pane takes focus |
| `h j k l`, arrows | focus left, down, up, right |
| `o` | focus the next pane |
| `H J K L` | move a border of the focused pane left, down, up, right (its own on that side, else the one on the other side), 2 columns or 1 row |
| `z` | zoom the focused pane, or unzoom; a focused float is maximised to the whole area, or put back |
| `f` | show or hide the tab's floats; with none, a new float |
| `m` | float mode |
| `=` | every split of the tab back to halves |
| `x` | close the focused pane, after `y` |
| `c` | a new tab |
| `n` / `p` / `1`-`9` | the next / previous tab, or the tab at that position |
| `,` | rename the tab at a prompt |
| `:` | the command line |
| `?` | the key list |
| `d` | detach |
| `w` `t` `r` `s` | pane, tab, resize and session mode |
| `g` | locked mode |
| Ctrl-Space | send Ctrl-Space (NUL) to the pane |

A key that is not in the table is dropped. The five sticky modes keep taking
their keys until Esc or Enter (Ctrl-Space goes to the prefix from them): pane
mode `| - h j k l` (and arrows) `x z o =`, `f` the floats as after the
prefix, `e` embed the focused float or float the focused tiled pane; tab mode `h l` (arrows, `n p`)
previous and next, `c` new, `x` close, `r` rename, `1`-`9`; resize mode `h j k
l` (arrows, `H J K L`) and `=`; session mode `d`; float mode (Floats, below). Locked mode passes every key
to the pane, the prefix included, and is left only with Ctrl-g. A close (`x`)
asks on the hint line; `y` closes and any other key keeps. The rename and
command prompts take printable keys, Backspace and Ctrl-u, run on Enter and are
left with Esc; confirm, the key list and the prompts go back to the sticky mode
they came from. The command line takes the table's action names and their
arguments: `split-right`, `split-down`, `focus left|right|up|down`,
`focus-next`, `resize DIRECTION [N]`, `zoom`, `equalize`, `close-pane`,
`new-tab`, `close-tab`, `next-tab`, `previous-tab`, `select-tab N`,
`rename-tab NAME`, `kill-session`, `rename-session NAME`, `detach`, `lock`,
and the ten float verbs (CLI.md, Floats); an unknown verb or a bad argument is
answered on the hint line. INPUT, PASTE and mouse events reach the pane only in
normal and locked mode, and are dropped in the others.

A refused split or new tab (too small, the pane limit, the memory budget, a
program that did not start) leaves everything as it was and is named on that
client's hint line for 2 s; a focus move with no neighbour does nothing.

**Floats.** A tab's floats (LAYOUT.md, Floats) are panes drawn over its tiled
panes, bottom first, the focused one on top. The prefix's `f` (and pane mode's)
shows or hides them together; showing focuses the most recently focused float,
hiding the most recently focused tiled pane. In a tab with none, `f` makes one:
a shell, in the focused pane's directory as a split's is, at the default rect
(half the tab area each way with its frame, centred), on top and focused. It
counts in the session's 32 panes, and is refused as a split is (`float
refused: 32 panes a session`, the memory budget, a program that did not
start). Pane mode's `e` tiles the focused float beside the most recently
focused tiled pane, or makes the focused tiled pane a float at the default
rect (never the tab's last tiled pane). `z` on a focused float maximises it to
the whole area and `z` again puts it back; the tab's zoom is not touched, and a
shown float is drawn over a zoomed pane. When the tab's last tiled pane closes,
its top float takes its place in the tree. A float's program hears its
inside's size (its rect less the frame); a float the area cannot hold is held
to it, and is back where it was when the area grows. A float hidden, or in a
tab not shown, keeps its size. A tab whose floats are hidden carries `^` on
the bar, after its other marks.

Float mode (the prefix's `m`; the mode field reads `FLOAT`) acts on the
focused float until Esc or Enter. `h j k l` (and arrows) move it 2 columns or
1 row, held inside the tab area. `H J K L` resize it with its top-left corner
held: `L` and `H` move its right edge out and in 2 columns, `J` and `K` its
bottom edge out and in 1 row, never below a float's minimum or past the area.
`n` makes a new float, `o` raises the bottom float and focuses it (from a
tiled pane, the next tiled pane), `e` tiles the float (or floats a focused
tiled pane, as pane mode's `e`), `c` centres it, `z` maximises it or puts it
back, `f` shows or hides the floats, and `x` closes the focused pane after
`y`. With no float focused, a move or resize key or `c` changes nothing and
the hint line says `no float focused` for 2 s. The hints come from the key table:
` hjkl move  HJKL size  n new  o next  e embed  c center  z zoom  f floats  +2`
at 80 columns. Locked mode passes `m`, as it passes every key.

The float verbs (CLI.md, Floats) do the same from the command line and from a
shell, on a target: `new-float [-d] [-x COL] [-y ROW] [-w WIDTH] [-h HEIGHT]`
(and, from a shell, `-c DIR` and `-- CMD`), `toggle-floats`, `show-floats`,
`hide-floats`, `move-float`, `resize-float`, `place-float`, `center-float`,
`float-pane` and `embed-pane`. Sent from a shell they act on the target float
without focusing it, so the stack is not changed by a verb that does not
raise. One that needs a float, aimed at a tiled pane, is refused
`not-a-float`. The `zoom` verb on a float maximises it, as `z` does.

The owner map gives each frame cell of the tab's float k (bottom first) the
code -2 - k, and the frame's glyphs are border cells: `┌ ─ ┐ │ └ ┘`, with
` pN ` (the pane's id) in the top edge from its third column and, when the
float's program has set a title (OSC 0 or 2), the title and a space, cut
before the corner, in the focus colour when the float is focused (no tiled
border is lit while a float has the focus). The title's bytes are read as
UTF-8, a byte that is not drawn as U+FFFD; control characters and zero-width
scalars are left out, and a glyph that would not fit before the corner ends
the label, so a wide one never crosses it (`float-title-frame` in the pane
rows). A tiled border carries no title. A tiled pane's cells under a float are not
composed; when the float hides, moves or closes they are composed from the
pane's live emulator, which went on being fed: nothing beneath is asked to
redraw. A tiled wide glyph whose right half a float covers is sent one
column wide, and one whose left half a float covers leaves its right half
blank in its rendition; a wide glyph of a title under another float is sent
the same way. The cursor is drawn only on a cell the owner map gives
the focused pane, so the cursor of a focused tiled pane beneath a float is not
drawn.

**A float's shadow** (`[float] shadow = true` in warren.toml, off by default;
CONFIG.md). Each shown float casts one: the column right of its frame, from its
second row to one below its last, and the row below it, from its second column
to one right of its last. A shadow cell is the cell beneath it, a pane's, a
border's or a lower float's frame's, drawn in palette 8 on palette 0 with
inverse cleared. The owner map is not changed: a shadow is the session's shade
flag a cell (cols x area bytes, kept only while shadows are on and counted in
the memory projection), set by the painter after each float, bottom first, and
cleared under every float painted above it, so a float is never shaded by one
beneath it. A click on a shadow cell reaches what is beneath, and a cursor under
it is drawn as before. A float that casts a shadow damages its rect and its
shadow when it moves, so one column's drag step reads 504 cells at 80x24 and
2,050 at 160x50 (`float-shadow-cells` and `float-shadow-reads` in
`src/compose_damage_test.lu`; `float-shadow` and `float-shadow-off` in the pane
rows). `source` turning shadows on or off draws every session's frames again.

**The mouse on floats.** A cell is hit-tested from the top: the bar's rows,
then the shown floats, the topmost first, then the tiled borders, then the
tiled panes (`layout.hit_at`). A cell a float covers is the float's, whatever
lies beneath it; a click never reaches a tiled pane through a float. A press
on an unfocused float, on any part of it, focuses and raises it, and the whole
gesture is the UI's, as the first gesture into an unfocused tiled pane is.
On the focused float:

| gesture | what it does |
|---|---|
| left drag on its top edge (both top corners included) | moves it with the pointer, held in the area |
| left drag on its left, right or bottom edge, or a bottom corner | moves that edge, or both, with the opposite edges held, never past the area nor below 4x3; its program hears the new size |
| a press, motion, release or wheel inside it | its program's, relative to its inside, when it asked for reports; otherwise selection and the wheel's scroll mode, as in a tiled pane |
| any other gesture on its frame | nothing |

A drag captures the float as a border drag captures a border: the capture
owns every motion and the release, anywhere. Each motion places the float
from where it was at the press, by the pointer's distance from the press, so a
motion report lost on the way changes only the path, not where the float ends.
A key, a client resize, another client's change to the layout, and a new
press each end the capture; a new press is then handled as any press. A
capture is nine ints a connection. A press on a tiled cell beside a shown
float focuses that tiled pane, and the floats stay shown above it.

**Drawing a float.** Ctrl and a left press inside a pane, tiled or a float's
inside, whose program asked for no mouse reports, from a client in normal
mode, draw a float from the press cell. A new float is made at once at the
minimum, 4x3, with its top-left at the press cell, on top and focused, running
a shell, as `new-float` makes one (and refused as it is, past the session's
panes or the memory budget); the tab's floats are shown. The drag is then
captured as that float's bottom-right corner, grabbed at the corner's cell, so
the corner follows the pointer and the release cell becomes the float's
bottom-right; every client sees it grow, its program hears each size, and each
step is a float move's damage-limited image. A Ctrl+click leaves the 4x3 float;
a drag up or left of the press holds it at 4x3. Where 4x3 does not fit from the
press cell, the hint line says `too small for a float here` and nothing is
made. Over a program that asked for reports, Ctrl's presses stay that
program's, as before (`mouse-float-draw-reporting-child`). A float that waits
for a pane slot made between turns is drawn on the next turn, and the drag's
motions in between change nothing but the path (`mouse-float-draw-sgr`,
`-legacy` and `-click` in the pane rows; `C13a` and `C13` at PAX's console).
The press is two ints a connection while it waits.

Alt+w closes other panes immediately but asks before the final close:
Escape or any non-yes key keeps the session, and `y` confirms. The warning
explicitly names the session, even at 20 columns.

**Closing.** A pane closes on `x` and `y` or when its program's terminal
ends; a tab closes with all its panes on `x` and `y` in tab mode; the last pane
of the last tab ends the session (as one pane did before). Keys, pastes, INPUT,
and focus reports go to the focused pane of the active tab. A mouse press
inside a shown pane focuses it. The first gesture into an unfocused pane
(press, motion and release) is consumed by the UI; later clicks in the focused
pane reach its program only when it asked for reports, relative to its rect.
The consumed gesture is tracked per client, so it does not swallow another
client's clicks. Clicking a painted tab label selects that tab, including a
wide glyph's continuation cell. Plain border clicks, overflow markers, the
session name, mode, clock and hint line stay inert. Left-dragging a border
moves the split originally hit along its own axis, with the same subtree
minimum clamps as keyboard resize. The gesture remains consumed outside the
pane area and through release; it cannot become input to a reporting child.
A different client's layout change, a key or a client resize cancels capture.
The gesture's own resizes preserve it. Chrome works in normal, locked,
prefix, pane, tab, resize and session modes; prompts, help and confirmation
own their input. Only normal and locked modes forward content mouse events.
The outer client enables all-motion reports so a child asking for 1003 can
receive hover; the server still filters 1000/1002/1003 and re-encodes 1006 or
legacy reports according to the child. When focus moves, a pane that asked for focus reports hears it lose
or take focus, and the clients take the new pane's title. A bell from the
active tab reaches the clients; titles come from the focused pane only.

**Tab hits and ACKs.** The painter's half-open display-cell spans are stored
with each connection's one immutable pending image. Only its exact, fully
sent image's ACK promotes those spans; duplicate or stale ACKs never promote
a newer map. Clicks use the last acknowledged spans, not labels recomputed
from live activity/name state. A stored id for a removed tab consumes the
gesture without selecting its successor. Mouse input waits for matching
acknowledged geometry after a size change.

There are exactly two fixed-capacity maps per connection, at most 32
scalar-only spans each. Publication and ACK overwrite those buffers in place;
promotion clears the pending map's active metadata immediately, and connection
reuse clears both maps. They retain no frame bytes or strings. If a close/
recreate batch changes tab ids but leaves all pixels and the cursor identical,
a 28-byte zero-cell v1 delta publishes the new identities for acknowledgement.
It repaints no unchanged cells; unchanged pixels and identities send nothing.

**The frame** is the session's size: the tab area, then line one of the bar
(the session's name and the tabs, the active one inverse; tabs that do not fit
leave out the far side of the active one, marked `<` or `>`; the client's mode
in a fixed field of nine columns, inverse and bold; at the right end the local
time, ` HH:MM `, from 40 columns, where narrower the mode field takes the end),
then the hint line: the mode's rows of the key table, `keys label` with the keys
inverse, two spaces apart, those that do not fit counted as `+N`. While idle
only `C-Space prefix` is shown; pressing the prefix reveals its action table,
and leaving the prefix or a mode restores the idle hint. A sticky mode keeps
its own hints until it ends. The line can instead show a
prompt with its cursor; the confirm question; or a message while one lasts.
The key list (`?`) is drawn over the tab area for that client only, one line a
binding, and scrolls with `j` and `k`.

**Scroll mode** is a client's window over one pane's retained history. Prefix
`[` opens it on the focused pane; a wheel notch up over a pane whose program
asked for no mouse reports, on its primary screen, opens it there. The window
is filled from the emulator's history ring at the pane's current width (soft
wraps, wide and combining glyphs and renditions as they were written), walking
back from the newest line only as far as it reaches, and history holds only
what is above the screen's first row, so no row shows twice. `j` and `k` (or
Down and Up) move it a row, PageDown and PageUp (or `C-f` and `C-b`) a window,
`d` and `u` half a window, `g` shows the oldest retained row and `G` the live
rows; `q`, Esc and Enter leave, and the prefix leaves for its table. The wheel
moves it three rows a notch. A window the wheel opened closes when it comes
back to the live rows; one opened with `[` stays until it is left. The window
is a snapshot: output goes on into the pane, other clients see it live, and
this client sees it on its next step, which keeps the same content in place
by its logical line and offset, or at the live rows. The pane's cursor is not
drawn over a window. A window whose pane closes ends the mode; a resized pane's
window is filled again at the new size on the same content. A window's two
buffers belong to its client and grow only between turns, outside the turn's
region: to its session's tab area once the client is attached, and to any
larger size a step asks for, which then waits for the next turn. Fills and
lookups allocate nothing. A line that goes on from history into the live rows
is one soft-wrapped line in the window.

**Search.** In scroll mode `?` opens a prompt toward older rows and `/` toward
newer rows, typed on the hint line after the `?` or `/` (Backspace and `C-u`
as in the other prompts); the mode field reads SEARCH. Enter searches and
returns to scroll mode, Esc returns without searching, and an empty line keeps
the last search. The text is literal and case-sensitive, 1 to 62 scalars, and
matches within one logical line: across soft wraps, never across a line break.
A combining mark is a scalar of its own. The search reads the pane's retained
history, oldest first, then its live rows; the alternate screen is not
searched. A new search starts at the window's edge, `?` at its bottom row and
`/` at its top row, whose own matches count; `n` searches again the same way
from the last match and `N` the other way. Neither end wraps: the hint line
says `no older match: TEXT` or `no newer match: TEXT` and the window stays. A
match the window shows leaves it in place; otherwise the window moves to put
the match's first row in its middle, clamped at the live rows and the oldest
row. The match is drawn inverse for that client wherever the window shows it,
until a selection starts or the mode ends; a match on the live rows is shown
on a snapshot of them. A search keeps a window the wheel opened. Positions are
logical (a line and a cell), so `n` after more output goes on from the same
text. A search allocates nothing and runs within the turn.

**Selection and the register.** A left press in the focused pane in normal
mode, when its program asked for no mouse reports (with Shift, even when it
did), or in the pane a client is looking back at, may begin a selection; Alt
and Ctrl presses stay the program's. Nothing happens until the pointer moves.
The first move opens the client's window at the pane's live rows as a snapshot
(scroll mode), unless it is already looking back, so output cannot shift the
text under the drag; the selection runs in reading order from the press cell
to the pointer, clamped to the pane it started in, and is drawn inverse for
that client alone. The wheel waits while a drag is held. Release copies the
text into the session's register (soft-wrapped rows join, other rows end with a
newline, a row part's trailing blanks are dropped, a wide glyph once, combining
marks after their base) and the hint line says `copied N bytes`; more than
65524 bytes is refused whole and the register keeps its text. A window the drag
opened closes at release; one that was looking back stays. A press and release
on one cell copies nothing. A copy is also sent, as CLIPBOARD, to the client
that made it when its HELLO set feature bit 3, and to no other client. A
program's own OSC 52 write is sent as CLIPBOARD to the session's clients with
that bit only when warren.toml's `[clipboard] programs` is true (CONFIG.md); by
default it goes nowhere. The server reads warren.toml once at start; a file it
refuses changes nothing and is named on each attaching client's hint line.
Prefix `]` pastes the register into the focused
pane under PASTE's rules: one bracketed paste when the program asked for 2004,
otherwise the text with control bytes other than tab, CR and LF removed. The
register is the session's, shared by its clients, and empty when the session
starts. Each
shown pane's grid is drawn in its rect. Border cells are `│` and `─`, with
`├ ┤ ┬ ┴ ┼` where borders meet. The border cells within one cell of the
focused pane's rect are drawn in colour 2; when exactly two panes show they
share one border along its length, so the half beside the focused pane is
marked instead (tmux 3.4 draws both rules the same way, measured by its
`tmux-focus-ring` rows). A zoomed tab draws no border.

**Marks and the clock.** A tab's label carries `Z` while the tab is zoomed,
`+` once a pane of it wrote while the tab was not shown, and `!` once one rang
the bell then (the bell itself reaches clients only from the shown tab);
showing the tab clears `+` and `!`. The clock is the local time (`TZ` or
`/etc/localtime`; UTC where no zone can be read). The first attached client
gets the current time in its first image. While any session has an attached
client, one timer updates the bars of attached sessions at each minute
boundary. The last client leaving disarms it. Command connections and
watchers do not display the bar.

**Damage.** A client's image is a delta against what it holds, over what may
have changed: the rects of the shown panes whose grids changed since its last
image, the bar's rows when they changed, and the whole frame after a layout
change (a split, a close, focus, a tab, zoom, a size), which is still a delta
unless the size changed. Output in a tab that is not shown composes nothing.
Within the cells a pane owns in the frame, only the rows its emulator changed
since that client's last image are read (another session's pane, shown at the
same place in its own frame, limits nothing here), and in each of them only the columns changed,
when every earlier change of the row was already in that image (else the whole
row). The emulator stamps each row's last change, its columns and the change
before it with the pane's tick, which moves once a feed and once a resize; the
client's shadow keeps each pane slot's gen and the tick it was composed
through, so a reused slot, a full image or a layout change reads every cell.
A float's move, resize, place, centre or drag step, and its program's title,
are not layout changes. The server compares the floats as it last painted
them with the floats now, place by place in the stack (`float_damage` in
`src/server/compose.lu`): a float whose pane, rect or focus changed gives its
old rect and its new, one whose title alone changed gives its top row, and
one on one side only gives its rect. A cell's chrome comes from the floats
whose rects hold it, so nothing outside those rects changed. The owner map
and border cells are repainted over those rects only, and each member's
shadow keeps them (at most eight; a ninth makes them one bounding rect) until
its next image reads them after the per-pane limit: a tiled cell a float
uncovered is read although its pane's emulator never changed. A client reads
every cell when its session's scan generation moved (a layout change, a
size); the layout generation still moves on a float move, so another
client's drag begun before it ends. A one-column drag step of the default
float reads its old and new rects together, 451 cells at 80x24 and 1,944 at
160x50, where a layout change reads 1,920 and 8,000, and a title change
reads the frame's width (`float-move-reads` and `float-title-reads` in
`src/compose_damage_test.lu`, gates on every system the gate runs, each
image also equal to a full rescan). Show, hide, raise, focus, a new float
and embed stay layout changes: the bar's marks or the tiled focus mark may
change with them.
A client's window and selection change without the emulator, so opening,
moving or closing a window, and a selection or search mark, read every cell
too (`scroll-live-edit` in the pane rows: a line the pane wrote while the
window looked back is drawn when the window closes, and none of its rows
stays).
Each frame cell is computed once an image (`src/compose_damage_test.lu`; the
damage-limited image equals a full rescan for two clients over seeded streams,
with two floats over a split moved, resized, given titles, raised, hidden and
shown between the chunks too, the moves and titles repainting only what
changed and the owner map then equal to a whole paint, and over every corpus
stream, `src/compose_corpus_rows.lu`).
Measured on Linux (`MEASURE` in the pane rows): a focus change between two
panes side by side at 80x24 is a 600-byte image and among three panes 314
bytes; a keystroke's image holds only the focused pane's cells; a split's new
prompt is drawn 18 ms after the key; a keystroke in a split is drawn in 2.4 ms
(p50) and 13.6 ms beside a flooding neighbour in the same tab. Those two were
measured while echoes waited 2 ms for quiet panes. On one Linux host, before
and after that wait went, in turn, twice each: a keystroke in a split went from
2.6 ms to 0.5 ms (p50), and beside the flooding neighbour, which still streams,
from 19 ms to 17 ms. A client's mode
change repaints only its own bar: revealing the prefix table (the mode field
and hint line) is 626 bytes at 80x24, and entering pane mode 888 bytes (854 before its hint line counted the two float keys). Resize
mode has no idle timeout; its arrows and letter keys keep resizing until
Escape, Enter or the prefix leaves it.

The focus-byte rows distinguish two schedules at 80x24. A prefix and action
sent together retain the 600/314-byte minima and 800/500-byte bounds. When
the prefix is drawn and acknowledged first, its reveal costs
`28 + 66 + 532 = 626` bytes (fixed frame fields, mode, hints). The action
then costs `28 + 572 + 66 + 260 = 926` bytes for two panes, or
`28 + 286 + 66 + 260 = 640` for three: border, mode and hint erasure all
changed. Necessary totals are 1552 and 1266; bounds of 1720 and 1400 add
168 and 134 bytes of headroom (about 11%). Every emitted cell is checked
against the preceding image: repainting an unchanged cell fails even below
the byte bound. No tab label, session name or clock cell is repainted by
these focus changes. Optional `WARREN_FOCUS_CAPTURE=1` prints exact frame
hex and per-run attribution after the measurements.

The float-byte row (`float-bytes`) bounds a float's images at 80x24, one tiled
shell and a fresh shell float (40x11 with its frame, at column 21, row 6), the
prefix and its key sent together: showing the float again is 600 to 720
bytes, hiding it 500 to 620, and a keystroke in the float exactly 54. As for
focus changes, an image that repaints an unchanged cell fails below the bound.

The float-drag row (`float-drag-bytes`) bounds one drag step at 80x24, the
same float over one tiled shell moved two columns right by its top edge: the
step's image measured 1,202 bytes, and the bound of 1,340 adds 138 (about
11%). An image that repaints an unchanged cell fails below the bound here too.

**Rows.** `src/pane_rows.lu` drives a real server through key events: split
sizes, keys reaching the focused pane, the window change a pane's program hears
after a split, a border move, zoom and a client resize (`--winch`), the hangup
a closed pane's program hears and its reaping (`--hup`), a pane's own end,
tabs, a resize reaching a tab that is not shown, zoom, the too-small, memory and
pane-count refusals, the frame's borders and bar cell for cell, a keystroke's
image held to the focused pane's rect, the bytes of a focus change, keystrokes
in a split and beside a flooding neighbour, the time of a split, a flat
resident size over 200 splits and closes, and the keys: the mode field and its
bytes, the hint lines, the prefix sent twice and locked mode reaching the pane
(`--read-bytes`), the four sticky modes, a close that asks, the rename and
command prompts, modes held per client, INPUT and PASTE dropped outside normal
and locked mode, and the key list drawn for one client and closed back to the
exact frame, across a minute too (every cell but the clock's, which reads the
host's time); line one at 20, 80 and 200 columns and with nine tabs at 40, the
zoom mark, the activity and bell marks, the clock and its minute, and (with
/proc) the threads and resident size a pane and a pane's resident cost from
1 to 32 tabs; and floats: a new float's frame, label and size, keys reaching
it, hiding and showing it over a tiled pane that wrote beneath it, the clamp
to a small client and back, the occluded cursor, embedding a float and
floating a tiled pane, the last tiled pane's close, tabs, zoom, maximise, two
clients, the bytes of a show, a hide and a keystroke, the time of a keystroke
in it beside one in a split and of its re-show (measured only), wide glyphs under its
edges and the `^` mark, then (with /proc) a flat resident size over 200 float
opens and closes and a float's resident cost from 1 to 31 floats; and the
mouse on floats, each in SGR and legacy reports: a press on a float never
reaching the tiled program beneath, focus and raise, reports relative to the
float's inside, a move by the top edge and a resize by each other edge and
corner, the wheel, a selection, a tiled pane beside a float, a capture ended
by another client's change, lost motions, and the bytes and time (measured
only) of a drag step. The gate
runs every row in the pane rows' default list, the mouse rows among them, then
the pane-count refusals (tabs, and a float) and, on Linux, the rows that read
/proc. The client rows drive the same
split end to end through the real client. The key table itself is held by `src/keys_test.lu` (every binding's
step, the hint lines at 80 and 40 columns, the key list, the command line),
natively, on the checked machine and under lupin. Differences from tmux, by ruling:
warren's split gives the first pane the smaller half (39 and 40 columns at 80,
where tmux gives 40 and 39), and a pane under its minimum is hidden where tmux
keeps 1-row panes.

## 9. Watchers (protocol version 2)

The server reads versions 1 and 2 (PROTOCOL.md section 7). It chooses as
`proto.negotiate` does; a connection that chose version 1 is served exactly as
sections 1 to 8 say. A version 2 connection's WELCOME lists every event kind,
1 to 11, whatever its role.

A watch connection (role 3) joins no session and no size set and is sent no
image. It is a connection as any other in the projection (`connection_bytes`),
and at most `MAX_WATCHERS` (8) are held at once, inside the 32 connections; a
ninth watch HELLO is answered REFUSE resource-limit (7) naming the cap, before
anything is made for it.

| State | Event | Actions | Next |
|---|---|---|---|
| accepted | valid watch HELLO, under the cap and the budget | WELCOME (version 2) | watching |
| accepted | watch HELLO at the cap or past the budget | REFUSE resource-limit | draining |
| watching | COMMAND | the verb as a command connection's; one REPLY of its id; stays | watching |
| watching | SUBSCRIBE | check every kind and the target; REPLY 0, or 1 naming the first fault (nothing changes) | watching |
| watching | PING | PONG | watching |
| watching | any other type, a malformed message, a duplicate HELLO | BYE protocol-error if safe | draining or closed |
| watching | EOF, read or write error | unregister, close | closed |

**What a watcher costs.** Every turn may change what a watcher is owed, and
none waits for it. The server keeps, per watcher, the values it last sent:
for each session slot its id, its name's hash and its layout generation, its
focused pane and its tabs' activity marks; for each pane slot its id, title
generation, directory source and hash and bells counted; for each tab its id,
session, index and name hash; for each connection slot whether it was sent
as attached. These are fixed tables, 3,456 bytes a watcher, made for all
eight when the server starts and reused by each watch connection after; they
never grow. A server-wide count moves at every change a watcher could be
owed: any turn that read something other than a pane's output, and a pane's
title, bell, reported directory, activity mark or end. At the turn's end a
watcher whose last whole comparison is older, whose queue is empty and whose
reply is not being written is compared against the tables, and what differs
is written as events, at most `WRITE_BUDGET` bytes a turn, the rest left for
the next turn its socket takes more. A slow watcher therefore misses intermediate
values and never the latest, and one that never reads holds only its socket's
buffer and these arrays.

**Closed and ended panes** cannot be compared once their slot is reused, so
the server keeps the last 64 of them in one ring of its own (id, session, tab,
closed or ended, and the status): each watcher holds the position it has read
to. A pane is ended when its program's end ended it (its master ended first),
and closed otherwise: by a key or verb, with its tab, or with its session. An
ended pane's number is its program's exit status, or 128 and the signal's
number; while that status is owed (the program has not been reaped) the
watcher's ring waits, at most `CLOSING_MS`, then sends 0. A watcher more than
64 behind is sent `lost` with the number it missed, and moves to the ring's
oldest. A pane made and ended between two of a watcher's reads is reported by
its end alone.

**Values.** A directory is sent once for each pane from wherever it is
learnt (an OSC 7 report, `/proc`, the start directory), and after that each
time the pane's program reports another. A session's end carries its name; a
tab's close carries no name, and its number is 0. A focus event names the
session's active tab and its focused pane.

**Initial state.** An accepted SUBSCRIBE with *initial* sets the watcher's
sent values to nothing for the kinds that are state, so that the same
comparison writes the current state: each session, tab and pane there is,
as created; each session's focus; each pane's directory; and each pane's
title once its program has set one. The server writes it and then the REPLY,
in that turn, past `WRITE_BUDGET` if it must (at most the tables' worth).
Bells, activity, clients and layout start from the current state, as every
kind does without *initial*: only changes after the REPLY are written. A target selects one session: a tab or pane
target selects the session that holds it. `lost` is written whatever was
asked.

**Trace.** `conn N: watching` at the WELCOME, `conn N: watcher own bytes B` at
admission, `conn N: SUBSCRIBE kinds K` and the refusals' reasons; the
projection line counts each watcher as a connection.

**Rows.** The session rows `watch-welcome`, `watch-commands`,
`watch-subscribe-refusals`, `watch-cap`, `watch-initial`,
`watch-pane-lifecycle`, `watch-kinds`, `watch-titles-coalesce` and
`watcher-projection` (from the trace); and, on Linux, the pane rows that read
the live-bytes counter and /proc, `watcher-live-bytes` and
`watcher-never-reads-flat`.

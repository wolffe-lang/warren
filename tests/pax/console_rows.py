#!/usr/bin/env python3
"""warren at PAX's console under QEMU: root's shell on the console's own terminal, keys from the emulated keyboard.

    console_rows.py --pax PAX_TREE --warren HOST_WARREN ISO WORK FIRMWARE KEYBOARD [ROWS]

PAX_TREE is a pax checkout; its tools/qemu-run boots ISO (q35, KVM, 2 GiB, the default VGA, so the console draws;
COM1 a socket this script holds; QMP for the monitor's `sendkey`). ISO is an image whose console runs an
interactive root shell with warren, stty, tr, id and tty on PATH. FIRMWARE is bios or uefi. KEYBOARD is usb (an xHCI
USB keyboard, qemu-run's --usb-kbd, with QEMU's usb-tablet beside it on the same bus, as pax's tools/pointer-session
puts it) or ps2 (the i8042; no USB controller, so no pointer). Command lines are typed through COM1's input, which the
console reads beside the keyboard; every key under test (the prefix, Ctrl-Space, which the console types as NUL,
and the keys after it) is the monitor's `sendkey` on the keyboard. The panes run /bin/sh with a scratch HOME.

The console mirrors what it draws to COM1. The screen is read by replaying those bytes through warren's own
emulator (HOST_WARREN vt-dump at the console's grid, 160x50), so a row reads cells, not a byte stream. COM1 also
carries the kernel's own lines (`user: ...`, between a program's writes), which an image booted `quiet` keeps off
the screen: they are taken out before the replay.

  C0 the console as warren finds it: root, its terminal, TERM, COLUMNS, LINES and the window it reports (printed)
  C1 `warren new -s con`: the session holds at the console's window, or at the documented 80x24 for a 0x0 one:
     `warren list-sessions`, typed inside the pane, shows it attached, from a shell that is not the console's
  C2 Ctrl-Space then |: a vertical border drawn
  C3 a command in the new pane, then Ctrl-Space and h and a command in the first: two shells, neither the console's
  C4 Ctrl-Space and d: `[detached from con]`, exit 0
  C5 `warren attach -t con`: the border and the earlier output drawn again; Ctrl-Space and d detach it again
  C6 `COLUMNS=160 LINES=50 warren new -s big` at a 0x0 window: the session at 160x50; Ctrl-Space and d detach it
  C7 `warren kill-server`: exit 0, and no warren process left (read from /proc)
  C8 (before C7) `warren attach -t con`, then `warren split-down` typed in its pane: exit 0, and a horizontal
     border the screen did not have before it
  C9 (before C7) `warren capture-pane -p -t p2` typed in the same pane: exit 0, and the text holds what the other
     pane printed in C3; then Ctrl-Space and d detach
  C10 (after C7) saved and restored: `warren new -s keep` in one directory, `warren split-right -c` another typed in
     its pane, a detach and `warren kill-server`; then `warren new -d -s probe` says it restored keep, and in
     `warren attach -t keep` each pane's `pwd` is its own directory, the border drawn
  C11 (after C9, before its detach) a float: Ctrl-Space and f draw a frame whose top edge reads back as
     `┌─ pN ─…┐` and whose bottom corners as `└` and `┘` (box-drawing glyphs, never `?`); a command typed in it
     prints inside the frame from a shell that is neither the console's nor a tiled pane's; Ctrl-Space and f
     again hide it, no corner left
  C12 (after C11, usb only) the mouse: Ctrl-Space and f show the float again; the tablet (QMP input-send-event,
     absolute axes at the cell's centre) clicks its top edge once, then presses there, moves 12 columns right and 4
     rows down a cell at a time and releases; the frame's top-left corner is then 12 and 4 cells from where it was,
     with the same pN; Ctrl-Space and f hide it again. The client must have asked the console for SGR reports (1006)
     with a tracking mode that reports held-button motion (it asks 1002), or no report reaches warren and the float
     stays
  C13a (after C12, usb only) Ctrl held through QMP reaches a program as Ctrl: the focused shell asks for SGR reports
     and reads one line; with Ctrl held (QMP input-send-event, the key down) the tablet clicks a cell of that pane,
     and the line holds a press with Ctrl (`<16;`); the same click without Ctrl, its control, holds `<0;`. No frame
     is drawn either time: a program that asked for reports keeps Ctrl's gestures. The probe is a script,
     /tmp/wh/p13.sh, written at the bare console after C0 (nine lines, counted back), so the pane is typed only
     `sh /tmp/wh/p13.sh N`; it prints `C13a-on-N` once the modes are on, the click lands on that line, and the
     answer is `C13a-16-N-END`, `C13a-0-N-END` or `C13a-none-N-END`
  C13 (after C13a, usb only) Ctrl and a left drag draw a float: the shell asks for nothing now; with Ctrl held the
     tablet presses on a cell of its pane, moves 20 columns right and 6 lines down a cell at a time and releases; a
     frame's `┌` is then at the press cell and its `┘` at the release cell. The new float's shell exits, and
     Ctrl-Space and f hide the floats again
ROWS is a comma list (default all: C0 to C13 on usb, C0 to C11 on ps2, whose leg has no pointer; C12, C13a or C13
asked on ps2 is refused). Each row prints PASS or FAIL by name with the firmware and keyboard. The last
line says how the run ended:
  CONSOLE-ROWS FIRMWARE KEYBOARD: PASS (N rows: …)   every asked row passed: exit 0 (exit 1 when no row ran)
  CONSOLE-ROWS FIRMWARE KEYBOARD: FAIL Cn,… (…)      the rows named failed: exit 1
  ROWS-END stopped: WHY   the work directory could not be made; the boot, the console's prompt or the monitor could
                          not be reached; the console closed or took no input for 60 s (saying how many bytes it
                          drew meanwhile: none is a hung console; NOTE lines before it give each processor's
                          state from the monitor, three samples a second apart); or the monitor failed: exit 2.
                          It follows
                          `ROWS-STOPPED why`, which carries what the console last showed; WHY is why up to its first
                          `: `. No CONSOLE-ROWS line is printed, so a reader of that line sees a leg that did not
                          finish.
Run it from a directory of its own: WORK must not exist.
"""
import argparse
import json
import re
import socket
import subprocess
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('--pax', required=True, type=Path)
ap.add_argument('--warren', required=True, type=Path)
ap.add_argument('iso', type=Path)
ap.add_argument('work', type=Path)
ap.add_argument('firmware', choices=['bios', 'uefi'])
ap.add_argument('keyboard', choices=['usb', 'ps2'])
ap.add_argument('rows', nargs='?', default=None)
args = ap.parse_args()
FW, KBD = args.firmware, args.keyboard
ROWS = (args.rows or 'C0,C1,C2,C3,C4,C5,C6,C7,C8,C9,C10,C11' + (',C12,C13a,C13' if KBD == 'usb' else '')).split(',')
for pointer_row in ('C12', 'C13a', 'C13'):
    if pointer_row in ROWS and KBD != 'usb':
        ap.error(f'{pointer_row} needs the usb leg: the ps2 leg has no USB controller, so no pointer')
COLS, LINES = 160, 50
WORK = args.work.resolve()
try:
    WORK.mkdir(parents=True, exist_ok=False)
except OSError as e:
    print(f'ROWS-STOPPED the work directory could not be made: {e}', flush=True)
    print('ROWS-END stopped: the work directory could not be made', flush=True)
    raise SystemExit(2)
raw = WORK / f'console-{FW}-{KBD}.serial'
raw.write_bytes(b'')
bad, asked = [], []
buf = bytearray()


def row(name, ok, what):
    asked.append(name)
    print(f'{"PASS" if ok else "FAIL"} {name} {FW} {KBD}: {what}', flush=True)
    if not ok:
        bad.append(name)


KERNEL_LINE = re.compile(rb'user: [^\r\n]*\r?\n')


def drawn(since=0):
    """COM1's bytes from `since` without the kernel's own lines: what the console drew."""
    return KERNEL_LINE.sub(b'', bytes(buf[since:]))


def screen():
    """The console's screen now: COM1's bytes so far replayed through warren's emulator, as lines of text."""
    path = WORK / 'replay.bin'
    path.write_bytes(drawn())
    out = subprocess.run([str(args.warren), 'vt-dump', '--cols', str(COLS), '--rows', str(LINES), str(path)],
                         capture_output=True, timeout=60).stdout.decode('utf-8', 'replace')
    lines = [[' '] * COLS for _ in range(LINES)]
    r = 0
    for line in out.splitlines():
        if line.startswith('row '):
            r = int(line.split()[1])
            continue
        m = re.match(r'^(\d+)(?:-(\d+))? (\d) (\S+)', line)
        if not m or r < 1:
            continue
        a, b, width, chars = int(m[1]), int(m[2] or m[1]), m[3], m[4]
        if width == '0' or chars == '-':
            continue
        ch = ''.join(chr(int(p, 16)) for p in chars.replace('U+', ' ').split('+') if p.strip())
        for c in range(a, b + 1):
            lines[r - 1][c - 1] = ch
    return [''.join(x).rstrip() for x in lines]


def shown(pattern, lines=None):
    for line in lines if lines is not None else screen():
        m = re.search(pattern, line)
        if m:
            return m
    return None


def pump(t):
    end = time.monotonic() + t
    while True:
        c.settimeout(max(0.05, min(0.3, end - time.monotonic())))
        try:
            b = c.recv(65536)
        except socket.timeout:
            b = None
        except OSError:
            return
        if b == b'':
            return
        if b:
            buf.extend(b)
            with open(raw, 'ab') as f:
                f.write(b)
        if time.monotonic() >= end:
            return


def stream_text(since=0):
    plain = re.sub(rb'\x1b\[[0-9;?<>= ]*[A-Za-z]|\x1b[()][A-Za-z0-9]|\x1b[=>78]|\x1b\][^\x07]*\x07', b'', drawn(since))
    return plain.replace(b'\r', b'').decode('utf-8', 'replace')


def until_stream(pattern, timeout, since):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(0.3)
        m = re.search(pattern, stream_text(since), re.M)
        if m:
            return m
        if q.poll() is not None:
            return None
    return None


def until_screen(pattern, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(0.5)
        m = shown(pattern)
        if m:
            return m
        if q.poll() is not None:
            return None
    return shown(pattern)


def typed(b):
    """A command line through COM1's input, 20 ms a byte. QEMU takes COM1's input only as the guest drains its UART,
    and the guest's console may be writing a frame to COM1 meanwhile: so while a byte waits, COM1's output is read on
    (a blocking send that read nothing could hold the guest's frame, and with it the guest's reading of its input).
    A byte the guest has not taken in 60 s ends the leg, saying how many bytes the console drew meanwhile."""
    for ch in b:
        waited = time.monotonic()
        drawn = len(buf)
        while True:
            try:
                c.settimeout(0)
                sent = c.send(bytes([ch]))
            except (BlockingIOError, socket.timeout):
                sent = 0
            except OSError as e:
                raise SystemExit(f'the console closed: {e}') from None
            if sent == 1:
                break
            if q.poll() is not None:
                raise SystemExit('the console closed: QEMU exited')
            if time.monotonic() - waited > 60:
                cpu_state()
                raise SystemExit(f'the console took no input for 60 s; it drew {len(buf) - drawn} bytes meanwhile')
            pump(0.05)
        time.sleep(0.02)
        pump(0)


def cpu_state():
    """Each processor's state from the monitor, three samples a second apart, as NOTE lines: `info registers`'s RIP,
    RFL (IF is its bit 9), CPL and HLT, and query-cpus-fast. A processor spinning in the kernel with interrupts off
    reads CPL=0, IF clear and the same RIP each time; an idle one reads HLT=1; a program's loop reads CPL=3."""
    if mon is None:
        return
    try:
        print(f"NOTE cpus {json.dumps(mon.cmd('query-cpus-fast').get('return'))}", flush=True)
        for k in range(3):
            for line in mon.hmp('info registers -a').splitlines():
                if 'RIP=' in line or line.startswith('CPU#'):
                    print(f'NOTE cpu sample {k}: {line.strip()}', flush=True)
            time.sleep(1)
    except SystemExit as e:
        print(f'NOTE the monitor gave no processor state: {e}', flush=True)


class Mon:
    def __init__(self, path):
        t0 = time.monotonic()
        while not path.exists() and time.monotonic() - t0 < 30:
            time.sleep(0.1)
        self.s = socket.socket(socket.AF_UNIX)
        self.s.settimeout(30)
        try:
            self.s.connect(str(path))
            self.r = self.s.makefile('rb')
            json.loads(self.r.readline())
        except (OSError, ValueError) as e:
            raise SystemExit(f'the monitor could not be reached: {e}') from None
        self.cmd('qmp_capabilities')

    def cmd(self, name, arguments=None):
        p = {'execute': name}
        if arguments is not None:
            p['arguments'] = arguments
        try:
            self.s.sendall(json.dumps(p).encode() + b'\n')
            while True:
                reply = json.loads(self.r.readline())
                if 'return' in reply or 'error' in reply:
                    return reply
        except (OSError, ValueError) as e:
            raise SystemExit(f'the monitor failed: {e}') from None

    def hmp(self, line):
        r = self.cmd('human-monitor-command', {'command-line': line})
        return r.get('return', '') if isinstance(r.get('return', ''), str) else ''

    def tablet(self):
        """`mouse_set` to QEMU's usb-tablet, by `info mice`'s name for it; False when there is none."""
        found = []
        for line in self.hmp('info mice').splitlines():
            m = re.match(r'^\s*\*?\s*Mouse #(\d+): (.*)$', line)
            if m:
                found.append((int(m[1]), m[2]))
        pick = [i for i, n in found if 'HID Tablet' in n]
        if not pick:
            print(f'NOTE no tablet in info mice: {found}', flush=True)
            return False
        self.hmp(f'mouse_set {pick[0]}')
        time.sleep(0.05)
        return True

    def send(self, *events):
        r = self.cmd('input-send-event', {'events': list(events)})
        if 'error' in r:
            print(f'NOTE input-send-event: {r}', flush=True)

    def at(self, col, line, pause=0.06):
        """The tablet at the centre of cell (col, line), both counted from 0 (the tablet's axes are 0 to 32767)."""
        self.send({'type': 'abs', 'data': {'axis': 'x', 'value': 32768 * (2 * col + 1) // (2 * COLS)}},
                  {'type': 'abs', 'data': {'axis': 'y', 'value': 32768 * (2 * line + 1) // (2 * LINES)}})
        time.sleep(pause)
        pump(0)

    def button(self, down, pause=0.06):
        self.send({'type': 'btn', 'data': {'down': down, 'button': 'left'}})
        time.sleep(pause)
        pump(0)

    def ctrl(self, down, pause=0.06):
        """Ctrl held (down) or let go on the emulated keyboard, by QMP's own key event."""
        self.send({'type': 'key', 'data': {'down': down, 'key': {'type': 'qcode', 'data': 'ctrl'}}})
        time.sleep(pause)
        pump(0)

    def sendkey(self, keys):
        """The monitor's own `sendkey KEYS` on the emulated keyboard."""
        r = self.cmd('human-monitor-command', {'command-line': f'sendkey {keys}'})
        if 'error' in r or r.get('return'):
            print(f'NOTE sendkey {keys}: {r}', flush=True)
        time.sleep(0.15)
        pump(0)


def prefix_then(key):
    mon.sendkey('ctrl-spc')
    pump(0.3)
    mon.sendkey(key)


def frame_top(lines):
    """The float's top edge, `┌─ pN ─…┐`: (line, column of `┌`, N), both counted from 0, or None."""
    for i, line in enumerate(lines):
        m = re.search(r'┌─ p(\d+) ─+┐', line)
        if m:
            return i, m.start(), m[1]
    return None


def border_on(lines):
    return any('│' in line for line in lines)


def across(lines):
    """The rows that hold a horizontal border: a run of at least 20 of U+2500."""
    return {i for i, line in enumerate(lines) if '─' * 20 in line}


com = WORK / 'com1.sock'
qmp_path = WORK / 'qmp.sock'
argv = [str(args.pax / 'tools/qemu-run'), '--firmware', FW, '--accel', 'kvm', '--timeout', '1500',
        '--serial-chardev', f'socket,path={com},server=on,wait=on']
if KBD == 'usb':
    argv += ['--usb-kbd']
argv += [str(args.iso.resolve()), '--', '-m', '2048M', '-qmp', f'unix:{qmp_path},server=on,wait=off']
if KBD == 'usb':
    argv += ['-device', 'usb-tablet,id=pax-tablet,bus=pax-usb.0,port=2']
print('qemu-run: ' + ' '.join(argv), flush=True)
q = subprocess.Popen(argv, cwd=args.pax, stdin=subprocess.DEVNULL, stdout=open(WORK / f'console-{FW}-{KBD}.qemu', 'wb'),
                     stderr=subprocess.STDOUT)
c = None
mon = None
stopped = ''
try:
    t0 = time.monotonic()
    while not com.exists() and time.monotonic() - t0 < 30:
        time.sleep(0.1)
    c = socket.socket(socket.AF_UNIX)
    try:
        c.connect(str(com))
    except OSError as e:
        raise SystemExit(f'the console could not be reached: {e}') from None
    up = until_stream(r'[$#] $', 300, 0)
    print(f'the console\'s prompt: {up is not None} after {time.monotonic() - t0:.0f} s; '
          + next((line for line in stream_text().splitlines() if line.startswith('kernel: ')), '(no kernel line)'), flush=True)
    if up is None:
        raise SystemExit('no prompt: ' + stream_text()[-600:])
    mon = Mon(qmp_path)
    s = len(buf)
    typed(b'export SHELL=/bin/sh HOME=/tmp/wh; mkdir -p $HOME; cd $HOME; '
          b'echo C0 uid=$(id -u) tty=$(tty) term=$TERM cols=[$COLUMNS] lines=[$LINES] size=[$(stty size)] pid=$$ C0-END\r')
    c0 = until_stream(r'^C0 uid=(\S+) tty=(\S+) term=(\S*) cols=\[(.*)\] lines=\[(.*)\] size=\[(.*)\] pid=(\d+) C0-END$', 20, s)
    console_pid = c0[7] if c0 else '?'
    if c0:
        print(f'MEASURE console uid={c0[1]} tty={c0[2]} TERM={c0[3]} COLUMNS=[{c0[4]}] LINES=[{c0[5]}] stty-size=[{c0[6]}]',
              flush=True)
    if 'C0' in ROWS:
        row('C0', c0 is not None and c0[1] == '0', f'the console: {c0[0] if c0 else repr(stream_text(s)[-200:])}')
    p13_lines = None
    if 'C13a' in ROWS:
        # C13a's probe, written here at the bare console, whose lines are not a pane's to repaint: then the pane is
        # typed only its short command line. No single quote inside, so each line is one quoted printf argument.
        until_stream(r'[$#] $', 10, s)
        for part in (b"""printf '%s\\n' 'printf "\\033[?1000h\\033[?1006h"' 'echo C13a-on-$1' 'read -r x' > /tmp/wh/p13.sh""",
                     b"""printf '%s\\n' 'printf "\\033[?1000l\\033[?1006l"' 'case "$x" in' >> /tmp/wh/p13.sh""",
                     b"""printf '%s\\n' '*"<16;"*) echo C13a-16-$1-END ;;' '*"<0;"*) echo C13a-0-$1-END ;;' >> /tmp/wh/p13.sh""",
                     b"""printf '%s\\n' '*) echo C13a-none-$1-END ;;' 'esac' >> /tmp/wh/p13.sh"""):
            s13w = len(buf)
            typed(part + b'\r')
            until_stream(r'[$#] $', 10, s13w)
        s13w = len(buf)
        typed(b'n=0; while read -r l; do n=$((n+1)); done < /tmp/wh/p13.sh; echo C13a-lines=$n\r')
        got = until_stream(r'^C13a-lines=(\d+)$', 10, s13w)
        p13_lines = got[1] if got else '?'
        until_stream(r'[$#] $', 10, s13w)
    size = '80x24'
    if c0 and re.fullmatch(r'\d+ \d+', c0[6]) and c0[6] != '0 0':
        rr, cc = c0[6].split()
        size = f'{cc}x{rr}'
    typed(b'warren new -s con\r')
    pump(3)
    typed(b'warren list-sessions; echo C1-pid=$$\r')
    listed = until_screen(r'con: (\d+x\d+) \((\d+) attached\)', 20)
    pane = until_screen(r'C1-pid=(\d+)', 10)
    if 'C1' in ROWS:
        ok = listed is not None and listed[1] == size and listed[2] == '1' and pane is not None and pane[1] != console_pid
        row('C1', ok, f'warren new -s con: listed {listed[0] if listed else "nothing"} (want {size}, 1 attached) from '
            f'pane shell {pane[1] if pane else "?"} (console shell {console_pid})'
            + ('' if ok else '; screen: ' + ' | '.join(line for line in screen() if line)[-400:]))
    prefix_then('shift-backslash')
    pump(2)
    border = until_screen('│', 10) is not None
    if 'C2' in ROWS:
        row('C2', border, f'Ctrl-Space then |: a border drawn: {border}')
    typed(b'echo C3-$$-R\r')
    right = until_screen(r'C3-(\d+)-R', 15)
    prefix_then('h')
    pump(1)
    typed(b'echo C3-$$-L\r')
    left = until_screen(r'C3-(\d+)-L', 15)
    if 'C3' in ROWS:
        ok = right is not None and left is not None and right[1] != left[1] and console_pid not in (right[1], left[1])
        row('C3', ok, f'the new pane\'s shell {right[1] if right else "?"}, after Ctrl-Space and h the first pane\'s '
            f'{left[1] if left else "?"} (console shell {console_pid})')
    s5 = len(buf)
    prefix_then('d')
    det = until_stream(r'\[detached from con\]', 20, s5)
    until_stream(r'[$#] $', 10, s5)
    s6 = len(buf)
    typed(b'echo C4-st=$?\r')
    st = until_stream(r'^C4-st=(\d+)$', 10, s6)
    if 'C4' in ROWS:
        row('C4', det is not None and st is not None and st[1] == '0',
            f'Ctrl-Space and d: {det[0] if det else repr(stream_text(s5)[-160:])}; exit {st[1] if st else "?"}')
    until_stream(r'[$#] $', 10, s6)
    s7 = len(buf)
    typed(b'warren attach -t con\r')
    again = until_screen(r'C3-\d+-[RL]', 15)
    lines = screen()
    redrawn = again is not None and border_on(lines)
    prefix_then('d')
    det2 = until_stream(r'\[detached from con\]', 20, s7)
    if 'C5' in ROWS:
        row('C5', redrawn and det2 is not None, f'warren attach -t con: the border and the earlier output drawn again: '
            f'{redrawn}; detached again: {det2 is not None}')
    until_stream(r'[$#] $', 10, s7)
    s8 = len(buf)
    typed(b'COLUMNS=160 LINES=50 warren new -s big\r')
    pump(3)
    typed(b'warren list-sessions\r')
    big = until_screen(r'big: (\d+x\d+) \((\d+) attached\)', 20)
    prefix_then('d')
    det3 = until_stream(r'\[detached from big\]', 20, s8)
    if 'C6' in ROWS:
        want = size if size != '80x24' else '160x50'
        row('C6', big is not None and big[1] == want and det3 is not None,
            f'COLUMNS=160 LINES=50 warren new -s big: listed {big[0] if big else "nothing"} (want {want}); '
            f'detached: {det3 is not None}')
    until_stream(r'[$#] $', 10, s8)
    s81 = len(buf)
    typed(b'warren attach -t con\r')
    until_screen(r'C3-\d+-[RL]', 15)
    pump(1)
    before = across(screen())
    typed(b'warren split-down; echo C8-st=$?-END\r')
    st8 = until_screen(r'C8-st=(\d+)-END', 20)
    pump(2)
    added = across(screen()) - before
    if 'C8' in ROWS:
        row('C8', st8 is not None and st8[1] == '0' and len(added) > 0,
            f'warren split-down typed in a pane: exit {st8[1] if st8 else "?"}; new horizontal border rows '
            f'{sorted(added) or "none"}' + ('' if added else '; screen: ' + ' | '.join(line for line in screen() if line)[-400:]))
    typed(b'c=$(warren capture-pane -p -t p2); s=$?; case "$c" in *C3-*-R*) r=has ;; *) r=not ;; esac; '
          b'echo C9-st=$s-$r-END\r')
    st9 = until_screen(r'C9-st=(\d+)-(has|not)-END', 20)
    if 'C9' in ROWS:
        row('C9', st9 is not None and st9[1] == '0' and st9[2] == 'has',
            f'warren capture-pane -p -t p2 typed in a pane: exit {st9[1] if st9 else "?"}; the other pane\'s C3 line '
            f'{"held" if st9 and st9[2] == "has" else "not held"}')
    prefix_then('f')
    pump(2)
    top = until_screen(r'┌─ p(\d+) ─+┐', 15)
    lines = screen()
    bottom = shown(r'└─+┘', lines)
    typed(b'echo C11-$$-F\r')
    inside = until_screen(r'│C11-(\d+)-F', 15)
    prefix_then('f')
    pump(2)
    lines = screen()
    gone = shown('┌', lines) is None and shown('┘', lines) is None
    if 'C11' in ROWS:
        tiled = {right[1] if right else '', left[1] if left else '', console_pid}
        ok = top is not None and bottom is not None and inside is not None and inside[1] not in tiled and gone
        row('C11', ok, f'Ctrl-Space and f: top edge {top[0][:24] if top else "not read"}…, bottom corners '
            f'{bottom is not None}; the float\'s shell {inside[1] if inside else "?"} (tiled {sorted(tiled)}); hidden '
            f'again: {gone}' + ('' if ok else '; screen: ' + ' | '.join(line for line in lines if line)[-400:]))
    if 'C12' in ROWS:
        prefix_then('f')
        pump(2)
        until_screen(r'┌─ p\d+ ─+┐', 15)
        lines = screen()
        was = frame_top(lines)
        now = None
        have = mon.tablet()
        if was is not None and have:
            line0, col0, _ = was
            mon.at(col0 + 1, line0)
            mon.button(True)
            mon.button(False)
            pump(1)
            mon.at(col0 + 1, line0)
            mon.button(True)
            for k in range(1, 13):
                mon.at(col0 + 1 + k, line0 + min(k, 4))
            mon.button(False)
            pump(2)
            end = time.monotonic() + 10
            while time.monotonic() < end:
                now = frame_top(screen())
                if now is not None and now[:2] != was[:2]:
                    break
                pump(0.5)
        ok = (was is not None and now is not None and now[0] == was[0] + 4 and now[1] == was[1] + 12
              and now[2] == was[2])
        was_at = (was[1], was[0]) if was else 'not read'
        now_at = (now[1], now[0]) if now else 'not read'
        row('C12', ok, f'the tablet on the top edge of p{was[2] if was else "?"}: the corner was at {was_at}, now '
            f'{now_at} (column, line, from 0; want 12 and 4 more); tablet {have}'
            + ('' if ok else '; screen: ' + ' | '.join(line for line in screen() if line)[-400:]))
        prefix_then('f')
        pump(2)
    if 'C13a' in ROWS or 'C13' in ROWS:
        have = mon.tablet()
        heard = []
        for n, held in ((1, True), (2, False)):
            s13 = len(buf)
            typed(b'sh /tmp/wh/p13.sh %d\r' % n)
            ready = until_screen(r'C13a-on-%d' % n, 10)
            pump(0.5)
            at = None
            for i, line in enumerate(screen()):
                j = line.find('C13a-on-%d' % n)
                if j >= 0:
                    at = (j, i)
            if ready is not None and at is not None and have:
                if held:
                    mon.ctrl(True)
                mon.at(at[0], at[1])
                mon.button(True)
                mon.button(False)
                if held:
                    mon.ctrl(False)
            pump(1)
            mon.sendkey('ret')
            got = until_stream(r'C13a-(16|0|none)-%d-END' % n, 10, s13)
            heard.append(got[1] if got else ('?' if ready is not None else 'not ready'))
        lines = screen()
        no_frame = shown('┌', lines) is None
        if 'C13a' in ROWS:
            ok = heard == ['16', '0'] and no_frame
            row('C13a', ok, f'a click on a pane whose program asked for reports, with Ctrl held through QMP: '
                f'{heard[0]} (want 16); without Ctrl, the control: {heard[1]} (want 0); a frame drawn: {not no_frame}; '
                f'tablet {have}; the probe script {p13_lines} lines (want 9)'
                + ('' if ok else '; screen: ' + ' | '.join(line for line in lines if line)[-400:]))
        typed(b'clear; echo C13-"here"\r')
        here = until_screen(r'C13-here', 10)
        pump(1)
        start = None
        for i, line in enumerate(screen()):
            j = line.find('C13-here')
            if j >= 0:
                start = (j, i)
        corner = None
        end = None
        if start is not None and have:
            col0, line0 = start
            mon.ctrl(True)
            mon.at(col0, line0)
            mon.button(True)
            for k in range(1, 21):
                mon.at(col0 + k, line0 + min(k, 6))
            mon.button(False)
            mon.ctrl(False)
            end = (col0 + 20, line0 + 6)
            stop = time.monotonic() + 10
            while time.monotonic() < stop:
                lines = screen()
                if (len(lines) > end[1] and len(lines[line0]) > col0 and lines[line0][col0] == '┌'
                        and len(lines[end[1]]) > end[0] and lines[end[1]][end[0]] == '┘'):
                    corner = True
                    break
                pump(0.5)
        lines = screen()
        if 'C13' in ROWS:
            ok = corner is True
            row('C13', ok, f'Ctrl and a left drag from {start} to {end} (column, line, from 0) on a shell that asked for '
                f'nothing: `┌` at the press and `┘` at the release: {ok}; tablet {have}'
                + ('' if ok else '; screen: ' + ' | '.join(line for line in lines if line)[-400:]))
        if corner:
            typed(b'exit\r')
            pump(2)
        if shown('┌', screen()) is not None:
            prefix_then('f')
            pump(2)
    prefix_then('d')
    until_stream(r'\[detached from con\]', 20, s81)
    until_stream(r'[$#] $', 10, s81)
    s9 = len(buf)
    typed(b'warren kill-server; echo C7-k=$?\r')
    kk = until_stream(r'^C7-k=(\d+)$', 20, s9)
    until_stream(r'[$#] $', 10, s9)
    pump(3)
    s10 = len(buf)
    typed(b'for d in /proc/[0-9]*; do c=$(tr "\\000" " " < $d/cmdline 2>/dev/null); case $c in *warren*) '
          b'echo "left ${d#/proc/} $c" ;; esac; done; echo C7-scanned\r')
    sc = until_stream(r'^C7-scanned$', 60, s10)
    left_over = [line for line in stream_text(s10).splitlines() if line.startswith('left ') and '*warren*' not in line]
    if 'C7' in ROWS:
        row('C7', kk is not None and kk[1] == '0' and sc is not None and not left_over,
            f'kill-server exit {kk[1] if kk else "?"}; warren processes left: {left_over or "none"}')
    until_stream(r'[$#] $', 10, s10)
    s11 = len(buf)
    typed(b'mkdir -p /tmp/wh/c10a /tmp/wh/c10b; cd /tmp/wh/c10a; warren new -s keep\r')
    pump(3)
    typed(b'warren split-right -c /tmp/wh/c10b; echo C10-split=$?-END\r')
    split10 = until_screen(r'C10-split=(\d+)-END', 15)
    pump(2)
    prefix_then('d')
    until_stream(r'\[detached from keep\]', 20, s11)
    until_stream(r'[$#] $', 10, s11)
    s12 = len(buf)
    typed(b'warren kill-server; warren new -d -s probe; echo C10-new=$?\r')
    newst = until_stream(r'^C10-new=(\d+)$', 40, s12)
    notice = re.search(r'warren: restored (\d+) saved sessions?: ([^\n]*)', stream_text(s12))
    until_stream(r'[$#] $', 10, s12)
    s13 = len(buf)
    typed(b'warren attach -t keep\r')
    pump(3)
    typed(b'echo C10-L=$(pwd)-END\r')
    left10 = until_screen(r'C10-L=(/\S*)-END', 15)
    prefix_then('l')
    pump(1)
    typed(b'echo C10-R=$(pwd)-END\r')
    right10 = until_screen(r'C10-R=(/\S*)-END', 15)
    bordered = border_on(screen())
    prefix_then('d')
    until_stream(r'\[detached from keep\]', 20, s13)
    until_stream(r'[$#] $', 10, s13)
    if 'C10' in ROWS:
        ok = (split10 is not None and split10[1] == '0' and newst is not None and newst[1] == '0' and notice is not None
              and 'keep' in notice[2].split(', ') and left10 is not None and left10[1] == '/tmp/wh/c10a'
              and right10 is not None and right10[1] == '/tmp/wh/c10b' and bordered)
        row('C10', ok, f'saved and restored: split {split10[1] if split10 else "?"}; new -d {newst[1] if newst else "?"}; '
            f'{notice[0] if notice else "no restore notice"}; left pane {left10[1] if left10 else "?"}, right pane '
            f'{right10[1] if right10 else "?"}, border {bordered}'
            + ('' if ok else '; screen: ' + ' | '.join(line for line in screen() if line)[-400:]))
    typed(b'warren kill-server\r')
    pump(2)
    print('NOTE the console\'s last lines: ' + ' | '.join(stream_text().strip().splitlines()[-4:]), flush=True)
except SystemExit as e:
    stopped = str(e) or 'stopped'
    print(f'ROWS-STOPPED {stopped}', flush=True)
finally:
    if c is not None:
        c.close()
    if q.poll() is None:
        q.terminate()
        try:
            q.wait(timeout=20)
        except subprocess.TimeoutExpired:
            q.kill()
            q.wait()
if stopped:
    print(f'ROWS-END stopped: {stopped.splitlines()[0].split(": ", 1)[0]}', flush=True)
    raise SystemExit(2)
print(f'CONSOLE-ROWS {FW} {KBD}: ' + ('FAIL ' + ','.join(bad) if bad else 'PASS') + f' ({len(asked)} rows: {",".join(asked)})',
      flush=True)
raise SystemExit(1 if bad or not asked else 0)

#!/usr/bin/env python3
"""fetch-toolchain's download, retried through a transient error of any kind.

    fetch_retry_rows.py

GitHub has answered a release download with HTTP 618, which curl's --retry
does not count as transient, so one bad answer ended a toolchain stage. Each
row runs exactly the command tools/fetch-toolchain.py builds (curl_argv)
against a loopback HTTP server that answers by a plan, so no network is used:

- fetch-retry-618: 618 once, then the archive's bytes. The command exits 0
  with the bytes on disk, after two requests.
- fetch-retry-gives-up: 618 always. The command fails, after at most four
  requests (one and three retries): a lasting error is still an error.
- fetch-argv-pinned-flags: -f, --retry 3, --connect-timeout 30 and
  --max-time 600 stay in the command.

Prints PASS or FAIL per row, then FETCH-RETRY-ROWS rows=N failed=M; exit 1
when any row fails.
"""
import http.server
import importlib.util
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BODY = b'wr-archive-bytes\n' * 64


def fetcher():
    spec = importlib.util.spec_from_file_location('fetch_toolchain', ROOT / 'tools' / 'fetch-toolchain.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Plan:
    """The statuses to answer, one a request; the last repeats."""

    def __init__(self, statuses):
        self.statuses = statuses
        self.requests = 0
        self.lock = threading.Lock()

    def next(self):
        with self.lock:
            i = self.requests
            self.requests += 1
        return self.statuses[min(i, len(self.statuses) - 1)]


def serve(plan):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            code = plan.next()
            if code == 200:
                self.send_response(200)
                self.send_header('Content-Length', str(len(BODY)))
                self.end_headers()
                self.wfile.write(BODY)
            else:
                self.send_response(code, 'Transient')
                self.send_header('Content-Length', '0')
                self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run_plan(statuses, work):
    plan = Plan(statuses)
    server = serve(plan)
    try:
        url = 'http://127.0.0.1:%d/lupin-0.0.0-target.tar.gz' % server.server_address[1]
        out = Path(work) / 'archive.tar.gz'
        argv = fetcher().curl_argv(url, out)
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        got = out.read_bytes() if out.exists() else None
        return done.returncode, plan.requests, got, done.stderr.strip()
    finally:
        server.shutdown()
        server.server_close()


def row_618(work):
    code, requests, got, err = run_plan([618, 200], work)
    if code != 0:
        return 'exit %d after %d request(s): %s' % (code, requests, err)
    if got != BODY:
        return 'exit 0 but the bytes on disk differ (%s)' % (None if got is None else len(got))
    if requests != 2:
        return 'exit 0 after %d requests, expected 2' % requests
    return ('', 'requests=%d bytes=%d' % (requests, len(got)))


def row_gives_up(work):
    code, requests, got, err = run_plan([618], work)
    if code == 0:
        return 'exit 0 from a server that only answers 618'
    if requests > 4:
        return '%d requests, past one and three retries' % requests
    return ('', 'requests=%d exit=%d' % (requests, code))


def row_pinned_flags(work):
    argv = fetcher().curl_argv('http://127.0.0.1:1/x', Path(work) / 'x')
    words = ' '.join(argv)
    missing = []
    if argv[0] != 'curl' or not any(a.startswith('-') and not a.startswith('--') and 'f' in a for a in argv[1:]):
        missing.append('-f')
    for pair in ('--retry 3', '--connect-timeout 30', '--max-time 600'):
        if (' %s ' % pair) not in (' %s ' % words):
            missing.append(pair)
    return ('missing: ' + ', '.join(missing)) if missing else ''


def main():
    rows = [('fetch-retry-618', row_618), ('fetch-retry-gives-up', row_gives_up),
            ('fetch-argv-pinned-flags', row_pinned_flags)]
    failed = 0
    for name, row in rows:
        with tempfile.TemporaryDirectory() as work:
            try:
                got = row(work)
            except Exception as e:  # a row that cannot run is a failing row, named
                got = '%s: %s' % (type(e).__name__, e)
        why, note = got if isinstance(got, tuple) else (got, '')
        if why:
            failed += 1
            print('FAIL %s %s' % (name, why), flush=True)
        else:
            print(('PASS %s %s' % (name, note)).rstrip(), flush=True)
    print('FETCH-RETRY-ROWS rows=%d failed=%d' % (len(rows), failed), flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

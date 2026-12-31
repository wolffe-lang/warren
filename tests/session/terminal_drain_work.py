#!/usr/bin/env python3
"""Hold the number of fresh 4 KiB terminal-drain blocks in a title flood.

The Linux allocation probe records every matching malloc/calloc/realloc and its
stack, including freed allocations. Count calls, not the difference between
heap snapshots. The runner supplies frame names resolved from the exact binary
and the monotonic timestamp of the 100,000-title sample in each server.
"""
import argparse
from pathlib import Path
import re
import sys


DRAIN = re.compile(r'^vt\.(?:take_(?:answers|events)|drain_(?:answers|notices)|clear_pending_(?:answers|events))$')
ARMS = ('watched', 'unwatched')


def count(rows, cutoff):
    blocks = 0
    for line in rows:
        clock, requested, *frames = line.split()
        if int(clock) <= cutoff and int(requested) == 4096 and any(DRAIN.fullmatch(frame) for frame in frames):
            blocks += 1
    return blocks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    bad = 0
    for arm in ARMS:
        path = args.evidence / f'{arm}.drain-work'
        first, *rows = path.read_text().splitlines()
        label, titles, cutoff = first.split()
        if label != 'CHECKPOINT' or int(titles) != 100000 or int(cutoff) <= 0:
            raise ValueError(f'invalid {arm} sample checkpoint')
        blocks = count(rows, int(cutoff))
        print(f'{"FAIL" if blocks else "PASS"} terminal-drain-work arm={arm} titles=100000 new-4k-blocks={blocks}')
        bad += blocks > 0
    return int(bool(bad))


if __name__ == '__main__':
    sys.exit(main())

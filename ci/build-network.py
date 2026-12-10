#!/usr/bin/env python3
"""Reject live Ubuntu acquisition in any oracle build instruction or output.

The two live URI spellings are permitted only as the input side of the exact
source-to-snapshot substitutions. The build itself runs with no network
(ci/oracle-image builds with --network=none, after ci/oracle-inputs has fetched
the locked packages), so this guards the recipe and its output, not the wire.
This is a narrow build policy, not a general shell interpreter or a
packet-capture claim.
"""
import argparse
import pathlib
import re

HOSTS = ('archive.ubuntu.com', 'security.ubuntu.com')
HOST_PATTERN = re.compile(r'(?i)(?<![a-z0-9_.-])(?:archive|security)\.ubuntu\.com\b')
REWRITES = tuple('s#http://%s/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#' % host for host in HOSTS)


def instructions(text):
    result, current = [], ''
    for line in text.splitlines():
        if not current and (not line.strip() or line.lstrip().startswith('#')):
            continue
        continued = line.rstrip().endswith('\\')
        current += line.rstrip()[:-1] + ' ' if continued else line
        if not continued:
            result.append(current.strip())
            current = ''
    if current:
        raise ValueError('unterminated build instruction')
    return result


def without_rewrites(text):
    for rewrite in REWRITES:
        text = text.replace(rewrite, '')
    return text


def check_line(text):
    if HOST_PATTERN.search(without_rewrites(text)):
        raise ValueError('live archive host in build command/output: ' + text.strip())


def check_recipe(text):
    snapshot = False
    runs = 0
    for number, line in enumerate(instructions(text), 1):
        check_line(line)
        if not line.startswith('RUN '):
            continue
        runs += 1
        clean = without_rewrites(line[4:])
        switch = clean.find('sed -i ') if all(word in line for word in REWRITES) else -1
        # An assignment defines the command; it is not an acquisition.
        clean = re.sub(r'apt="apt-get[A-Za-z0-9_ :./=+-]*"', '', clean)
        clean = re.sub(r'packages="[a-z0-9+ .-]*"', '', clean)
        switch = clean.find('sed -i ') if switch >= 0 else -1
        for match in re.finditer(r'\$apt\b|(?<![A-Za-z0-9_-])(?:apt-get|curl|wget)\b', clean):
            tail = clean[match.start():].split(';', 1)[0]
            if match.group(0) in ('curl', 'wget'):
                raise ValueError('unapproved network command in RUN %d: %s' % (number, tail))
            if 'install --no-download' in tail:
                continue
            if not (snapshot or 0 <= switch < match.start()):
                raise ValueError('package/index acquisition precedes the snapshot switch in RUN %d' % number)
        snapshot = snapshot or switch >= 0
    if not runs or not snapshot:
        raise ValueError('the recipe has no proved source-to-snapshot switch')
    return runs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--recipe', type=pathlib.Path)
    source.add_argument('--log', type=pathlib.Path)
    args = parser.parse_args()
    try:
        if args.recipe:
            runs = check_recipe(args.recipe.read_text())
            print('PASS oracle-no-live-archive build-steps=%d' % runs)
        else:
            for line in args.log.read_text().splitlines():
                check_line(line)
            print('PASS oracle-no-live-archive build-output')
        return 0
    except (OSError, ValueError) as error:
        print('FAIL oracle-no-live-archive ' + str(error), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

#!/usr/bin/env python3
"""Determine the next stable SemVer from reachable vMAJOR.MINOR.PATCH tags."""

import os
import re
import subprocess


def git(*args):
    return subprocess.check_output(['git', *args], text=True).strip()


def next_release(tags, head_tags, messages):
    versions = []
    for tag in tags:
        match = re.fullmatch(r'v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', tag)
        if match:
            versions.append((tuple(map(int, match.groups())), tag))
    if not versions:
        return 'v0.1.0', True
    current, tag = max(versions)
    if tag in head_tags:
        return tag, False
    major, minor, patch = current
    if re.search(r'(?im)^(?:\w+(?:\([^\n)]*\))?!:|BREAKING[ -]CHANGE:)', messages):
        major, minor, patch = major + 1, 0, 0
    elif re.search(r'(?im)^feat(?:\([^\n)]*\))?:', messages):
        minor, patch = minor + 1, 0
    else:
        patch += 1
    return f'v{major}.{minor}.{patch}', True


def main():
    tags = git('tag', '--merged', 'HEAD', '--list', 'v*').splitlines()
    valid = [(tuple(map(int, m.groups())), tag) for tag in tags if (m := re.fullmatch(r'v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', tag))]
    latest = max(valid)[1] if valid else None
    messages = git('log', '--format=%B', f'{latest}..HEAD' if latest else 'HEAD')
    version, publish = next_release(tags, git('tag', '--points-at', 'HEAD').splitlines(), messages)
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
        output.write(f'version={version}\npublish={str(publish).lower()}\n')


if __name__ == '__main__':
    main()

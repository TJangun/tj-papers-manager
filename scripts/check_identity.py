#!/usr/bin/env python3
"""Verify that every commit in a range carries the allowed public identity.

Usage:
  python3 scripts/check_identity.py [--range <rev-range> | --all] [--verbose]

Default range: HEAD. ``--all`` checks every ref (used by CI).

The policy lives in docs/COMMIT-IDENTITY.md. A failing public CI log must not
repeat the identity it is rejecting, so values are redacted unless ``--verbose``
is passed (local use only).
"""
import argparse
import re
import subprocess
import sys

ALLOWED_AUTHOR_NAME = 'TJangun'
ALLOWED_AUTHOR_EMAIL = '91322917+TJangun@users.noreply.github.com'
ALLOWED_COMMITTERS = (
    (ALLOWED_AUTHOR_NAME, ALLOWED_AUTHOR_EMAIL),
    # GitHub's web editor commits as GitHub <noreply@github.com> when the account
    # keeps its email private.
    ('GitHub', 'noreply@github.com'),
)
ALLOWED_MESSAGE_EMAILS = frozenset((ALLOWED_AUTHOR_EMAIL, 'noreply@github.com'))
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
FIELD_SEP = '\x1f'
RECORD_SEP = '\x1e'
LOG_FORMAT = '%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1e'


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Verify commit author/committer/message identities.',
    )
    parser.add_argument('--all', action='store_true', help='check every ref (CI)')
    parser.add_argument(
        '--range', dest='rev_range', metavar='REV_RANGE',
        help='explicit revision range, e.g. origin/main..HEAD',
    )
    parser.add_argument(
        '--verbose', action='store_true',
        help='print raw identities (local use only)',
    )
    args = parser.parse_args(argv)
    if args.all and args.rev_range:
        parser.error('--all and --range are mutually exclusive')

    log_args = ['git', 'log', '--format=' + LOG_FORMAT]
    if args.all:
        log_args.append('--all')
    else:
        log_args.append(args.rev_range or 'HEAD')

    try:
        proc = subprocess.run(
            log_args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding='utf-8', errors='replace', check=False,
        )
    except OSError:
        print('commit-identity: git log failed', file=sys.stderr)
        return 2
    if proc.returncode != 0:
        print('commit-identity: git log failed', file=sys.stderr)
        return 2

    commits = []
    for record in proc.stdout.split(RECORD_SEP):
        record = record.lstrip('\n')
        if not record.strip():
            continue
        fields = record.split(FIELD_SEP, 5)
        if len(fields) != 6:
            print('commit-identity: could not parse git log output', file=sys.stderr)
            return 2
        sha, author_name, author_email, committer_name, committer_email, message = fields
        commits.append({
            'sha': sha,
            'author_name': author_name,
            'author_email': author_email,
            'committer_name': committer_name,
            'committer_email': committer_email,
            'message': message,
        })

    def mask(value):
        return value if args.verbose else '(redacted)'

    problems = []
    for commit in commits:
        sha = commit['sha'][:10]
        if (commit['author_name'] != ALLOWED_AUTHOR_NAME
                or commit['author_email'] != ALLOWED_AUTHOR_EMAIL):
            problems.append((
                sha, 'author',
                '{} <{}>'.format(mask(commit['author_name']), mask(commit['author_email'])),
            ))
        committer_ok = any(
            name == commit['committer_name'] and email == commit['committer_email']
            for name, email in ALLOWED_COMMITTERS
        )
        if not committer_ok:
            problems.append((
                sha, 'committer',
                '{} <{}>'.format(
                    mask(commit['committer_name']), mask(commit['committer_email']),
                ),
            ))
        for email in EMAIL_RE.findall(commit['message']):
            if email not in ALLOWED_MESSAGE_EMAILS:
                problems.append((sha, 'message', mask(email)))

    if problems:
        print(
            'commit-identity: {} problem(s) in {} commit(s)'.format(
                len(problems), len(commits),
            ),
            file=sys.stderr,
        )
        for sha, field, detail in problems:
            print('  {}  {}  {}'.format(sha, field, detail), file=sys.stderr)
        print(
            'commit-identity: refusing this range; see docs/COMMIT-IDENTITY.md',
            file=sys.stderr,
        )
        return 1

    print('commit-identity: {} commit(s) OK'.format(len(commits)))
    return 0


if __name__ == '__main__':
    sys.exit(main())

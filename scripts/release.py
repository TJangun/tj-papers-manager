#!/usr/bin/env python3
"""Publish the current working tree as one clean snapshot commit, then push.

Public history is a series of curated snapshots, never the full local history.
Each release squashes everything since ``origin/main`` into one commit made
under the allowed public identity and pushes only ``main``.

Usage:
  python3 scripts/release.py --message "release: ..." [--dry-run] [--allow-dirty-test]

Steps, in order:
  1. refuse a dirty working tree (except explicit --allow-dirty-test)
  2. run the test suite; stop if it fails
  3. verify no personal/local data is tracked
  4. save the current HEAD to the local branch backup-full-history
  5. reset --soft origin/main, drop private plans, add -A, commit as TJangun
  6. push main

Any failed step stops the release before the next one runs.
"""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWED_NAME = 'TJangun'
ALLOWED_EMAIL = '91322917+TJangun@users.noreply.github.com'

# Paths that must never reach the public branch, even if someone staged them.
FORBIDDEN = [
    re.compile(r'^storage/'),
    re.compile(r'^weekly_recsys_arxiv_ids\.'),
    re.compile(r'(^|/)\.backup/'),
    re.compile(r'(^|/)\.superpowers/'),
    re.compile(r'(^|/)\.claude/'),
    re.compile(r'(^|/)manual_doc/'),
    re.compile(r'(^|/)docs/superpowers/plans/'),
    re.compile(r'(^|/)docs/vision-page-translation\.md$'),
    re.compile(r'(^|/)\.env(?:\.|$)'),
    re.compile(r'\.(?:db|sqlite|sqlite3|pdf|log)$'),
]

# Directories that are local-only even if an older commit tracked them.
LOCAL_ONLY_DIRS = (
    '.superpowers',
    'manual_doc',
    'docs/superpowers/plans',
)


def fail(text):
    print('release: ' + text, file=sys.stderr)
    raise SystemExit(1)


def git(args, capture=True):
    return subprocess.run(
        ['git'] + args,
        cwd=str(ROOT),
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        encoding='utf-8', errors='replace', check=False,
    )


def git_out(args):
    proc = git(args)
    if proc.returncode != 0:
        fail('git {} failed: {}'.format(' '.join(args), (proc.stderr or '').strip()))
    return proc.stdout.strip()


def leaked(files):
    bad = []
    for path in files:
        if any(pattern.search(path) for pattern in FORBIDDEN):
            bad.append(path)
    return bad


def main(argv=None):
    parser = argparse.ArgumentParser(description='Publish a clean snapshot commit and push main.')
    parser.add_argument('--message', required=True, help='commit message (<= 200 chars)')
    parser.add_argument('--dry-run', action='store_true', help='run checks, change nothing')
    parser.add_argument(
        '--allow-dirty-test', action='store_true',
        help='allow a dirty working tree (local debugging only)',
    )
    args = parser.parse_args(argv)
    message = args.message.strip()
    if not message:
        fail('缺少 --message（提交信息）。例：--message "release: ..."')
    if len(message) > 200:
        fail('提交信息超过 200 字，写短一点')

    # 1. The release is the current tree; half-finished changes must not slip in.
    dirty = git_out(['status', '--porcelain'])
    if dirty and not args.allow_dirty_test:
        fail('工作树有未提交改动，先 commit 或 stash：\n' + dirty)

    # 2. Tests must be green before anything becomes public.
    print('release: 跑测试…')
    test_script = ROOT / 'scripts' / 'run_tests.sh'
    proc = subprocess.run([str(test_script)], cwd=str(ROOT), check=False)
    if proc.returncode != 0:
        fail('测试未通过，已停止发布')
    print('release: 测试通过')

    # 3. Dangerous files must not be tracked.
    tracked = git_out(['ls-files']).splitlines()
    bad = leaked(tracked)
    if bad:
        fail('这些文件不该出现在公开分支里：\n' + '\n'.join(bad))
    for local_file in ('storage/papers.db', 'weekly_recsys_arxiv_ids.csv'):
        if (ROOT / local_file).exists():
            if git(['check-ignore', '-q', local_file]).returncode != 0:
                fail('{} 存在但未被 .gitignore 忽略，已停止发布'.format(local_file))
            print('release: 本地数据 {} 仍在本地，已确认被 .gitignore 忽略'.format(local_file))

    # 4. Baseline and branch checks happen before any ref changes.
    branch = git_out(['rev-parse', '--abbrev-ref', 'HEAD'])
    if branch != 'main':
        fail('当前在 {}，只能在 main 上发布'.format(branch))
    base = os.environ.get('RELEASE_BASE', 'origin/main')
    if git(['rev-parse', '--verify', '--quiet', base]).returncode != 0:
        fail('找不到基线 {}：先 git fetch origin'.format(base))
    ahead = int(git_out(['rev-list', '--count', '{}..HEAD'.format(base)]))
    behind = int(git_out(['rev-list', '--count', 'HEAD..{}'.format(base)]))
    print('release: 在 {}，相对 {}：本地领先 {}、落后 {}'.format(branch, base, ahead, behind))
    if behind > 0:
        fail('{} 有本地没有的提交，先 git pull --rebase，否则推送会被拒或是非快进'.format(base))
    if ahead == 0:
        fail('相对 {} 没有新提交，也没有可发布的改动'.format(base))

    if args.dry_run:
        print('release: --dry-run，到此为止（没有改任何东西）')
        return 0

    # 5. Squash everything since the public baseline into one snapshot commit.
    pre_head = git_out(['rev-parse', 'HEAD'])
    backup = git(['branch', '-f', 'backup-full-history', 'HEAD'])
    if backup.returncode != 0:
        fail('无法备份当前 HEAD 到 backup-full-history：' + (backup.stderr or '').strip())
    print('release: 当前 HEAD 已备份到 backup-full-history（{}）'.format(pre_head[:7]))

    proc = git(['reset', '--soft', base])
    if proc.returncode != 0:
        fail('git reset --soft 失败：' + (proc.stderr or '').strip())
    for path in LOCAL_ONLY_DIRS:
        git(['rm', '-r', '-q', '--cached', '--ignore-unmatch', path])
    proc = git(['add', '-A'])
    if proc.returncode != 0:
        fail('git add -A 失败：' + (proc.stderr or '').strip())

    staged = git_out(['diff', '--cached', '--name-only']).splitlines()
    if not staged:
        fail('没有任何改动可发布')
    bad = leaked(staged)
    if bad:
        fail('暂存区里混进了不该发布的文件：\n' + '\n'.join(bad))

    print('release: 将提交 {} 个文件的改动'.format(len(staged)))
    commit = subprocess.run(
        [
            'git', '-c', 'user.name=' + ALLOWED_NAME, '-c', 'user.email=' + ALLOWED_EMAIL,
            'commit', '-q', '-m', message,
        ],
        cwd=str(ROOT), check=False,
    )
    if commit.returncode != 0:
        fail(
            '提交失败。旧 HEAD 在 backup-full-history（{}）；'
            '排查后可用 git reset --soft {} 恢复'.format(pre_head[:7], pre_head)
        )
    head = git_out(['rev-parse', '--short', 'HEAD'])
    print('release: 已提交 {}'.format(head))

    # 6. Push only main; the pre-push hook checks every outgoing commit.
    print('release: 推送…')
    push = subprocess.run(['git', 'push', 'origin', 'main'], cwd=str(ROOT), check=False)
    if push.returncode != 0:
        fail('推送失败；提交 {} 已在本地，排查后重试 git push origin main'.format(head))
    print('release: 完成 —— {} 已推到 origin/main'.format(head))
    return 0


if __name__ == '__main__':
    sys.exit(main())

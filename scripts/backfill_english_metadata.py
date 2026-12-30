#!/usr/bin/env python3
"""Backfill official English metadata for papers holding Chinese in `title`.

Repairs rows written by the old direct-write quick-add flow, which put the
Chinese share title/abstract into `Paper.title` / `Paper.abstract` and left
`title_zh` NULL.

Usage:
    python3 scripts/backfill_english_metadata.py             # 只读：列出待修复论文
    python3 scripts/backfill_english_metadata.py --apply     # 拉取官方英文并写库
    python3 scripts/backfill_english_metadata.py --apply --limit 10
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.backfill import backfill_all   # noqa: E402
from core.db import init_db              # noqa: E402


def _short(value, width=58):
    text = (value or '').replace('\n', ' ').strip()
    if len(text) <= width:
        return text
    return text[:width - 1] + '…'


def _print_result(result):
    marker = {'updated': '✓', 'failed': '✗', 'pending': '·'}.get(
        result['status'], '?'
    )
    line = '  {} #{:<4} {:<13} {}'.format(
        marker, result['id'] or '-', result['arxiv_id'] or '-',
        _short(result['old_title']),
    )
    if result['new_title']:
        line += '\n        -> {}'.format(_short(result['new_title']))
    if result['error']:
        line += '\n        !! {}'.format(_short(result['error'], 90))
    print(line)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='补全论文库中缺失的官方英文元数据'
    )
    parser.add_argument(
        '--apply', action='store_true',
        help='真正拉取并写库（默认只读：不联网、不写库）',
    )
    parser.add_argument(
        '--limit', type=int, default=None,
        help='本次最多处理多少篇',
    )
    args = parser.parse_args(argv)

    # init_db() also rolls back stale in-progress statuses, so it is a write —
    # only run it when we are actually repairing.
    if args.apply:
        init_db()

    print('模式：{}'.format(
        'APPLY（拉取官方英文并写库）' if args.apply else 'DRY-RUN（只读，不联网）'
    ))
    print('来源：arXiv 官方（abs 页面优先，Atom API 兜底），不使用第三方')
    print()

    summary = backfill_all(
        apply=args.apply,
        limit=args.limit,
        on_result=_print_result if args.apply else None,
    )

    print()
    print('命中 {} 篇（上限 {}）'.format(
        summary['total'],
        args.limit if args.limit is not None else '不限',
    ))

    if args.apply:
        print('已修复 {} 篇，失败 {} 篇'.format(
            summary['updated'], summary['failed']
        ))
        if summary['failed']:
            print('失败论文保持原样，可稍后重跑本脚本。')
    else:
        for result in summary['results']:
            print('  #{:<4} {:<13} {}'.format(
                result['id'], result['arxiv_id'] or '-',
                _short(result['old_title']),
            ))
        print()
        print('加 --apply 才会真正拉取并写库。')

    return 0


if __name__ == '__main__':
    sys.exit(main())

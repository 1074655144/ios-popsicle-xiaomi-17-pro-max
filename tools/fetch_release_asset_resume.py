#!/usr/bin/env python3
"""Resilient GitHub Release asset downloader with HTTP Range resume.

Usage:
  python3 tools/fetch_release_asset_resume.py ASSET_URL OUT [--expected-size N]

Downloads via the API asset URL with Accept: application/octet-stream using
small Range requests that survive flaky connections. Progress is appended to
OUT so an interrupted run can simply be re-invoked with the same arguments.
Read-only network fetch; never touches the phone, partitions, AVB or CI runs.
"""
import argparse
import os
import subprocess
import sys
import time
import urllib.request

CHUNK = 1 << 20  # 1 MiB per Range request


def token():
    if os.environ.get('GITHUB_TOKEN'):
        return os.environ['GITHUB_TOKEN']
    p = subprocess.run(['git', 'credential', 'fill'],
                       input=b'protocol=https\nhost=github.com\n\n',
                       capture_output=True, timeout=30)
    for line in p.stdout.decode(errors='replace').splitlines():
        if line.startswith('password='):
            return line.split('=', 1)[1]
    return ''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('url')
    ap.add_argument('out')
    ap.add_argument('--expected-size', type=int, default=0)
    a = ap.parse_args()
    tok = token()
    url = a.url
    out = a.out
    have = os.path.getsize(out) if os.path.isfile(out) else 0
    total = a.expected_size
    if not total:
        req = urllib.request.Request(url, method='HEAD',
                                     headers={'Authorization': f'Bearer {tok}',
                                              'Accept': 'application/octet-stream'})
        with urllib.request.urlopen(req, timeout=60) as r:
            v = r.headers.get('Content-Length')
            total = int(v) if v else 0
    print(f'asset total={total} have={have}', flush=True)
    if have >= total > 0:
        print('already complete', flush=True)
        return
    mode = 'ab' if have else 'wb'
    with open(out, mode) as f:
        while have < total or total == 0:
            end = min(have + CHUNK - 1, total - 1) if total else have + CHUNK - 1
            req = urllib.request.Request(url, headers={
                'Authorization': f'Bearer {tok}',
                'Accept': 'application/octet-stream',
                'Range': f'bytes={have}-{end}',
            })
            for attempt in range(6):
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        data = r.read()
                    if not data:
                        raise IOError('empty range')
                    f.write(data)
                    f.flush()
                    have += len(data)
                    break
                except Exception as e:
                    if attempt == 5:
                        raise
                    time.sleep(1 + attempt)
            if total and have % (8 << 20) < CHUNK:
                print(f'  {have}/{total} ({100*have//total}%)', flush=True)
            if total == 0 and 'Content-Range' in locals():
                pass
    print(f'done: {out} {os.path.getsize(out)} bytes', flush=True)


if __name__ == '__main__':
    main()

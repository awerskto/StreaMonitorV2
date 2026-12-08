#!/usr/bin/env python3
"""Odświeża pulę proxy świeżą listą publicznych serwerów.

Pula z pliku `proxies.json` to serwery sprzed kilku dni; większość z
nich już nie odpowiada. Ten skrypt bierze świeżą listę z publicznych
źródeł, sprawdza każdy serwer i zostawia w puli te, które naprawdę
przekazują ruch do Chaturbate.

Użycie:
    python3 tools/refresh_proxy_pool.py [--room ROOM] [--count N]
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from streamonitor.utils.proxy_config import load_full, save, test_proxy  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

UA = "Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"

SOURCES = [
    'https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt',
    'https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt',
    'https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/all/data.txt',
    'https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt',
]


def fetch_sources():
    """The addresses of the public lists."""
    urls = []
    for source in SOURCES:
        try:
            r = requests.get(source, timeout=30, headers={'User-Agent': UA})
            if r.status_code != 200:
                print(f'  źródło niedostępne: {source} ({r.status_code})')
                continue
            found = 0
            for line in r.text.splitlines():
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if '://' not in line:
                    line = 'http://' + line
                if line not in urls:
                    urls.append(line)
                    found += 1
            print(f'  {source}: {found} adresów')
        except Exception as e:
            print(f'  źródło nie odpowiada: {source} ({str(e)[:50]})')
    return urls


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--room', default='aoifeoneal',
                        help='the room the servers are tested against')
    parser.add_argument('--count', type=int, default=600,
                        help='how many addresses to test')
    parser.add_argument('--out', default='',
                        help='write the working servers to this file')
    args = parser.parse_args()

    print('pobieram listy…')
    urls = fetch_sources()
    print(f'łącznie {len(urls)} unikalnych adresów')

    random = __import__('random')
    random.shuffle(urls)
    urls = urls[:args.count]

    print(f'testuję {len(urls)} serwerów…')
    started = time.time()
    working = []

    def check(url):
        return url, test_proxy(url, room=args.room, timeout=10)

    with ThreadPoolExecutor(max_workers=40) as pool:
        for index, (url, result) in enumerate(pool.map(check, urls)):
            if result.get('ok'):
                working.append(url)
                print(f'  DZIAŁA: {url:38s} {result.get("country")} '
                      f'{result.get("latency")} ms')
            if (index + 1) % 50 == 0:
                print(f'  ...{index + 1}/{len(urls)} ({len(working)} działających)')

    print(f'\nsprawdzono {len(urls)} w {time.time() - started:.0f} s, '
          f'działa {len(working)}')

    if working:
        full = load_full()
        pool_list = list(full['pool'])
        for url in working:
            if url not in pool_list:
                pool_list.append(url)
        meta = full['meta']
        for url in working:
            meta[url] = {'ok': True, 'country': None, 'latency': None,
                          'error': None, 'tested_at': time.time()}
        save(full['rules'], pool_list, meta)
        print(f'pula ma teraz {len(pool_list)} serwerów')

    if args.out and working:
        with open(args.out, 'w') as handle:
            handle.write('\n'.join(working))
        print(f'zapisano do {args.out}')


if __name__ == '__main__':
    main()

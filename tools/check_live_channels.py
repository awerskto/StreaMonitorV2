#!/usr/bin/env python3
"""Sprawdza, które kanały z puli proxy nadają teraz.

Przed długim testem trzeba wiedzieć, ile kanałów w ogóle nagrywa —
przy jednym kanale i jednym serwerze dysk zapełni się po kilku
godzinach, przy kilkunastu szybciej.

Każdy kanał jest sprawdzany przez **własny** serwer i, gdy ten nie
działa, przez całą pulę.
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

UA = "Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0"
URL = "https://chaturbate.com/get_edge_hls_url_ajax/"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def status_of(room, proxy=None, timeout=15):
    session = requests.Session()
    session.headers.update({"User-Agent": UA, "X-Requested-With": "XMLHttpRequest"})
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    try:
        r = session.post(URL, data={"room_slug": room, "bandwidth": "high"},
                          timeout=timeout)
        data = r.json()
        return data.get("room_status"), bool(data.get("url"))
    except Exception:
        return None, False


def check(room, own, pool):
    """The first server that hands out the url of the room."""
    for proxy in (own or []) + pool:
        status, has_url = status_of(room, proxy)
        if status == "public" and has_url:
            return room, proxy
        time.sleep(0.3)
    return room, None


def main():
    proxies = json.load(open(os.path.join(ROOT, 'proxies.json')))
    pool = proxies.get('_pool', [])
    rooms = []
    for key in proxies:
        if key.startswith('_') or '/' not in key:
            continue
        rooms.append((key.split('/', 1)[1], proxies[key]))

    print(f'kanałów: {len(rooms)} | serwerów w puli: {len(pool)}\n')
    live = []
    with ThreadPoolExecutor(max_workers=8) as pool_exec:
        for room, proxy in pool_exec.map(lambda r: check(r[0], r[1], pool), rooms):
            if proxy:
                live.append((room, proxy))
                print(f'  NADAJE  {room:24s} przez {proxy}')
            else:
                print(f'  offline {room}')

    print(f'\nnadających: {len(live)}')
    with open('/tmp/opencode/live_channels.json', 'w') as handle:
        json.dump(dict(live), handle, indent=2)
    print('zapisano do /tmp/opencode/live_channels.json')


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Watcher: szuka kanałów, które nadają, i przełącza na nie monitoring.

Nocny test długo trwałych nagrań potrzebuje kanału, który właśnie
nadaje. Kanały z `proxies.json` to jedyna pula znanych kanałów
geoblokowanych, ale większość z nich milczy.

Watcher przechodzi cyklicznie po puli proxy, sprawdza status każdego
kanału przez jego serwer i:

* kanał, który nadaje, dostaje pełną listę serwerów (failover),
* kanał, który milczy, jest wyłączany, żeby nie pytać w kółko.

Kanały są dopisywane do `config.json`, więc aplikacja sama je nagrywa.
"""
import argparse
import json
import os
import sys
import time

import requests

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")
URL = "https://chaturbate.com/get_edge_hls_url_ajax/"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROXIES = os.path.join(ROOT, 'proxies.json')
CONFIG = os.path.join(ROOT, 'config.json')


def log(message):
    print(f'{time.strftime("%H:%M:%S")} {message}', flush=True)


def status_of(room, proxy=None, timeout=20):
    """The status of a room: (status, has_url)."""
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


def load(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except Exception:
        return {}


def save(path, data):
    with open(path, 'w') as handle:
        json.dump(data, handle, indent=4)


def rooms_of(proxies):
    """The channels of the pool, without the bookkeeping entries."""
    rooms = set()
    for key in proxies:
        if key.startswith('_') or '/' not in key:
            continue
        rooms.add(key.split('/', 1)[1])
    return sorted(rooms)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--interval', type=int, default=300,
                        help='seconds between the rounds')
    parser.add_argument('--once', action='store_true',
                        help='one round and exit')
    parser.add_argument('--pool', default='',
                        help='extra rooms, comma separated')
    args = parser.parse_args()

    proxies = load(PROXIES)
    pool = proxies.get('_pool', [])
    rooms = rooms_of(proxies)
    for extra in args.pool.split(','):
        extra = extra.strip()
        if extra:
            rooms.append(extra)
    rooms = sorted(set(rooms))
    log(f'kanałów w puli: {len(rooms)} | serwerów proxy: {len(pool)}')

    while True:
        live = []
        for room in rooms:
            own = proxies.get(f'Chaturbate/{room}') or pool
            for proxy in own:
                status, has_url = status_of(room, proxy)
                if status == 'public' and has_url:
                    live.append((room, proxy))
                    # The channel gets the whole pool, so the failover has
                    # somewhere to go when this server dies.
                    proxies[f'Chaturbate/{room}'] = list(pool)
                    log(f'NADAJE  {room:24s} przez {proxy}')
                    break
                time.sleep(0.4)
            else:
                log(f'offline {room}')

        # The configuration: only the channels that are live are monitored.
        config = load(CONFIG)
        kept = []
        for entry in config:
            if entry.get('username') in {r for r, _ in live}:
                entry['running'] = True
                kept.append(entry)
            else:
                entry['running'] = False
                kept.append(entry)
        save(CONFIG, kept)
        save(PROXIES, proxies)
        log(f'nadających: {len(live)} → {sorted(r for r, _ in live)}')

        if args.once:
            return
        time.sleep(args.interval)


if __name__ == '__main__':
    main()

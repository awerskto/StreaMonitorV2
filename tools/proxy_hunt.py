"""Hunt for geo-restricted Chaturbate channels.

Chaturbate keeps one global room list, but the stream url of a room is
handed out per region. The hunt: rooms the global list marks public whose
url this server cannot get, but a proxy can. Such a room is registered and
bound to the proxy that reaches it.

Usage:
    python -m tools.proxy_hunt [--add] [--sample N] [--room ROOM]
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

LIST_URL = 'https://chaturbate.com/affiliates/api/onlinerooms/?format=json&wm=DkfRj'
UA = 'Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:135.0) Gecko/20100101 Firefox/135.0'
API = 'http://127.0.0.1:5090'
AUTH = 'admin:admin'


def local_candidates(sample):
    """The public rooms of the global list whose url this server cannot get."""
    response = requests.get(LIST_URL, headers={'User-Agent': UA}, timeout=20)
    data = response.json()
    public = [m for m in data if m.get('current_show') == 'public'
              and (m.get('age') or 99) >= 18]
    public.sort(key=lambda m: -(m.get('num_users') or 0))
    candidates = public[:sample]
    print(f'lista globalna: {len(data)} pokoi, public: {len(public)}, '
          f'próbkuję {len(candidates)} (największe widownie)')

    blocked = []

    def probe_local(room):
        name = room['username']
        try:
            r = requests.post('https://chaturbate.com/get_edge_hls_url_ajax/',
                              headers={'User-Agent': UA, 'X-Requested-With': 'XMLHttpRequest'},
                              data={'room_slug': name, 'bandwidth': 'high'}, timeout=12)
            info = r.json()
            if info.get('room_status') == 'public' and info.get('url'):
                return None
            # A live room per the list, but no url from this region.
            return room
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=12) as pool_exec:
        for result in pool_exec.map(probe_local, candidates):
            if result:
                blocked.append(result)
    print(f'bez url lokalnie (kandydaci): {len(blocked)}')
    return blocked


def unblock_through_pool(room, pool, meta):
    """Which server of the pool hands out the url of this room."""
    name = room['username']
    for proxy in pool:
        country = (meta.get(proxy) or {}).get('country') or '??'
        try:
            r = requests.post('https://chaturbate.com/get_edge_hls_url_ajax/',
                              headers={'User-Agent': UA, 'X-Requested-With': 'XMLHttpRequest'},
                              data={'room_slug': name, 'bandwidth': 'high'},
                              proxies={'http': proxy, 'https': proxy}, timeout=15)
            info = r.json()
            if info.get('room_status') == 'public' and info.get('url'):
                print(f'  ZDOBYTY: {name:26s} przez {proxy} ({country})')
                return proxy, country
        except Exception:
            continue
    return None, None


def register(name, proxy):
    """Bind the proxy FIRST, then register the channel.

    The order matters: the application resolves the proxy when the instance
    is created, so the rule has to sit in proxies.json before that.
    """
    full = load_full()
    full['rules'][f'Chaturbate/{name}'] = [proxy]
    save(full['rules'], full['pool'], full['meta'])
    import base64
    token = base64.b64encode(AUTH.encode()).decode()
    response = requests.post(
        f'{API}/api/v2/streamers',
        headers={'Authorization': f'Basic {token}',
                 'X-Requested-With': 'strea',
                 'Content-Type': 'application/json'},
        json={'username': name, 'site': 'CB'}, timeout=20)
    return response.status_code in (200, 201)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--add', action='store_true',
                        help='register the found channels and bind the proxies')
    parser.add_argument('--sample', type=int, default=300,
                        help='how many public rooms to probe locally')
    parser.add_argument('--limit', type=int, default=8,
                        help='how many confirmed rooms to register')
    args = parser.parse_args()

    blocked = local_candidates(args.sample)

    full = load_full()
    print(f'\npróbuję przez {len(full["pool"])} serwerów puli…')
    confirmed = []
    for room in blocked:
        proxy, country = unblock_through_pool(room, full['pool'], full['meta'])
        if proxy:
            confirmed.append({'name': room['username'], 'proxy': proxy,
                              'country': country,
                              'users': room.get('num_users')})

    print(f'\n=== POLOWANIE: {len(confirmed)} kanałów zdobytých przez proxy ===')
    for entry in confirmed:
        print(f'  {entry["name"]:28s} przez {entry["proxy"]:26s} '
              f'({entry["country"]}, widzów {entry["users"]})')

    if args.add and confirmed:
        added = 0
        for entry in confirmed[:args.limit]:
            if register(entry['name'], entry['proxy']):
                added += 1
                print(f'  + zarejestrowano {entry["name"]} (przez {entry["proxy"]})')
            time.sleep(0.5)
        print(f'rejestrowanych: {added}')


if __name__ == '__main__':
    main()

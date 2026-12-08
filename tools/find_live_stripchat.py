#!/usr/bin/env python3
"""Znajduje nadające kanały StripChata (bez proxy).

Kanały są z sitemapy zdjęć, ich id z API użytkowników, a stan z
`models/list` — tych samych endpointów, których używa aplikacja. Model
nadaje, gdy `isLive` jest prawdziwe albo gdy ma `hlsPlaylist`.

Użycie:
    python3 tools/find_live_stripchat.py [--count N] [--out PLIK]
"""
import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import requests

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")
HEADERS = {"User-Agent": UA}
SITEMAP = 'https://stripchat.com/photos-1.xml'
ID_URL = 'https://hu.stripchat.com/api/front/users/user-ids/{}'
LIST_URL = 'https://stripchat.com/api/front/models/list?'


def session():
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def nicks_from_sitemap(limit):
    s = session()
    text = s.get(SITEMAP, timeout=40).text
    out = []
    for url in re.findall(r'<loc>([^<]+)/photos/', text):
        nick = url.rsplit('/', 1)[-1]
        if nick and nick not in out:
            out.append(nick)
        if len(out) >= limit:
            break
    return out


def id_of(nick):
    try:
        s = session()
        r = s.get(ID_URL.format(nick), timeout=12)
        data = r.json()
        return str(data['id']) if data.get('id') else None
    except Exception:
        return None


def models_of(ids):
    """The state of the models, in batches of a hundred."""
    out = {}
    s = session()
    for start in range(0, len(ids), 100):
        batch = ids[start:start + 100]
        try:
            r = s.get(LIST_URL + '&'.join(f'modelIds[]={i}' for i in batch), timeout=25)
            data = r.json()
        except Exception:
            continue
        for model in data.get('models', []):
            out[str(model.get('id'))] = model
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--count', type=int, default=1500,
                        help='how many names from the sitemap to check')
    parser.add_argument('--out', default='/tmp/opencode/live_stripchat.json')
    args = parser.parse_args()

    names = nicks_from_sitemap(args.count)
    print(f'nicków ze sitemapy: {len(names)}', flush=True)

    with ThreadPoolExecutor(max_workers=24) as pool:
        found = list(pool.map(id_of, names))
    ids = [i for i in found if i]
    print(f'znalezionych id: {len(ids)}', flush=True)

    models = models_of(ids)
    print(f'modeli w models/list: {len(models)}', flush=True)

    live = []
    for model_id, model in models.items():
        url = model.get('hlsPlaylist') or model.get('hlsUrl') or model.get('streamUrl')
        if url or model.get('isLive'):
            live.append({
                'id': model_id,
                'username': model.get('username'),
                'url': url,
                'isLive': model.get('isLive'),
                'status': model.get('status'),
            })
    print(f'nadających: {len(live)}')
    for item in live[:10]:
        print('  ', item['username'], '| live:', item['isLive'], '|', (item['url'] or '')[:80])

    if live:
        with open(args.out, 'w') as handle:
            json.dump(live, handle, indent=2)
        print(f'zapisano do {args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

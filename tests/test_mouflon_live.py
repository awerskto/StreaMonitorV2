"""Test: aplikacja odszyfrowuje playliste StripChata bez pliku z kluczami.

Scenariusz pokrywa obie drogi:
  - klucz z publicznego repozytorium (sha256 klucza jako keystream),
  - klucz z publicznej listy keystreamow (bez znajomosci klucza).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests

from streamonitor.sites.stripchat import StripChat

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")


def find_live_channel(session):
    """Znajduje kanal, ktory w tej chwili nadaje."""
    import json
    import re
    names = []
    text = session.get('https://stripchat.com/photos-1.xml', timeout=40).text
    for url in re.findall(r'<loc>([^<]+)/photos/', text):
        nick = url.rsplit('/', 1)[-1]
        if nick and nick not in names:
            names.append(nick)
        if len(names) >= 40:
            break
    ids = []
    for nick in names:
        try:
            data = session.get(
                f'https://hu.stripchat.com/api/front/users/user-ids/{nick}', timeout=12).json()
            if data.get('id'):
                ids.append(str(data['id']))
        except Exception:
            continue
    for start in range(0, len(ids), 100):
        batch = ids[start:start + 100]
        try:
            models = session.get(
                'https://stripchat.com/api/front/models/list?'
                + '&'.join(f'modelIds[]={i}' for i in batch), timeout=25).json().get('models', [])
        except Exception:
            continue
        for model in models:
            if model.get('isLive'):
                return str(model['id']), model.get('username')
    return None, None


def main():
    session = requests.Session()
    session.headers.update({"User-Agent": UA})

    room_id, username = find_live_channel(session)
    if not room_id:
        print('Nie znaleziono kanału, który nadaje')
        return 1
    print(f'kanał: {username} ({room_id})')

    master = session.get(
        f'https://edge-hls.doppiocdn.com/hls/{room_id}/master/{room_id}_auto.m3u8',
        timeout=25).text
    variants = [line for line in master.splitlines()
                if line.startswith('http') and '.m3u8' in line]
    pkeys = [line.split(':')[3] for line in master.splitlines()
             if 'MOUFLON' in line.upper()]
    if not variants or not pkeys:
        print('Brak wariantów albo tagów MOUFLON')
        return 1
    print(f'pkey w playliscie: {len(pkeys)}')

    # sprawdzamy kazdy klucz: czy odszyfrowuje fragment tak, ze da sie
    # pobrac segment
    checked = 0
    for pkey in pkeys:
        variant = session.get(
            f'{variants[0]}&psch=v2&pkey={pkey}', timeout=25).text
        if 'MOUFLON:URI' not in variant:
            continue
        decoded = StripChat.m3u_decoder(variant)
        if not decoded:
            print(f'  {pkey}: nie odszyfrowano')
            continue
        segment = None
        for line in decoded.splitlines():
            if line.startswith('http') and line.endswith('.mp4'):
                segment = line
                break
        if not segment:
            print(f'  {pkey}: brak segmentu w playliscie')
            continue
        response = session.get(segment, timeout=25)
        ok = response.status_code == 200 and len(response.content) > 1000
        print(f'  {pkey}: segment HTTP {response.status_code} '
              f'{len(response.content)} B -> {"OK" if ok else "FAIL"}')
        if ok:
            checked += 1
            break

    print(f'\nudanych odszyfrowan: {checked}')
    return 0 if checked else 1


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Generuje plik `stripchat_mouflon_keys.json` na własny użytek.

Klucze deszyfrujące StripChata (`pdkey`) rotują razem z wersją
modułu odtwarzacza (MMP). W module są zakodowane — zwykłym base64 z
przesuniętym alfabetem — i dlatego trzeba je **odkodować**, żeby
zapisać je lokalnie.

Mechanizm (ustalony 2026-12-07):
* moduł: `featureSettings.MMPExternalSourceOrigin` z API configu +
  `playerModuleExternalLoading.mmpVersion` z HTML-a strony,
* tablica zakodowanych stringów: funkcja `Tr()`,
* dekoder: funkcja `Rr(e)` — `e -= 254`, potem base64 z alfabetem
  `abcdefghijklmnopqrstuvwxyz...` zamiast standardowego,
* `pkey` jest jawny w kodzie (`searchParams.set("pkey","...")`).

Skrypt zapisuje pary do `stripchat_mouflon_keys.json` — pliku, którego
repozytorium **nie zawiera** (jest na liście ignorowanych).
"""
import argparse
import base64
import json
import os
import re
import sys
import time

import requests

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
}
CONFIG_URL = 'https://stripchat.com/api/front/v3/config/static'
PAGE_URL = 'https://stripchat.com/'

# The alphabet of the module: the usual base64, but starting with the
# lower case letters.
ALPHABET = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/='

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS_FILE = os.path.join(ROOT, 'stripchat_mouflon_keys.json')


def session():
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def fetch(s, url, tries=3):
    """The site answers with an empty body when it is asked too often."""
    for attempt in range(tries):
        try:
            r = s.get(url, timeout=30)
            if r.status_code == 200 and r.text:
                return r.text
        except Exception as e:
            print(f'  {url}: {e}')
        time.sleep(2 + attempt * 2)
    return ''


def decode_shifted(value):
    """The base64 of the module: the same alphabet, starting lower case.

    The module builds the string without the padding, so it has to be added
    back before the decoding.
    """
    shifted = value.translate(str.maketrans(
        ALPHABET, 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/='))
    shifted += '=' * (-len(shifted) % 4)
    try:
        raw = base64.b64decode(shifted)
    except Exception:
        return ''
    # The module runs the bytes through decodeURIComponent, so the bytes have
    # to be valid utf-8.
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('utf-8', 'replace')


def module_url(s):
    """The url of the module of the player and its version."""
    origin = version = ''
    cfg = fetch(s, CONFIG_URL)
    if cfg:
        try:
            static = json.loads(cfg)['static']
            origin = ((static.get('featureSettings') or {})
                      .get('MMPExternalSourceOrigin') or '')
        except Exception:
            pass
    time.sleep(1)
    html = fetch(session(), PAGE_URL)
    m = re.search(r'playerModuleExternalLoading[^}]{0,80}?mmpVersion["\\]*:["\\]*"([^"\\]+)"', html)
    if not m:
        m = re.search(r'mmpVersion["\\]*:["\\]*"([^"\\]+)"', html)
    if m:
        version = m.group(1)
    return origin, version


def encoded_table(module):
    """The table of the encoded strings of the module."""
    m = re.search(r'function Tr\(\)\{var e=\[([^\]]{100,})\]', module)
    if not m:
        return []
    return re.findall(r'"([^"]*)"', m.group(1))


def decoded_strings(table):
    """All the decoded strings with their index."""
    out = []
    for index, value in enumerate(table):
        plain = decode_shifted(value)
        if plain:
            out.append((index, plain))
    return out


def find_pkey(module):
    """The pkey, which is in the code as it is."""
    m = re.search(r'searchParams\.set\("pkey","([^"]+)"\)', module)
    return m.group(1) if m else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true',
                        help='save the pairs to the keys file')
    parser.add_argument('--pairs', default='',
                        help='the pairs to save, "pkey:pdkey" separated by commas')
    parser.add_argument('--playlist', default='',
                        help='the url of a playlist: the key is taken from its tag')
    parser.add_argument('--module', action='store_true',
                        help='look for the key in the module of the player')
    args = parser.parse_args()

    pairs = {}
    for item in args.pairs.split(','):
        item = item.strip()
        if ':' in item:
            key, value = item.split(':', 1)
            pairs[key.strip()] = value.strip()

    # The playlist of a channel: the tag carries the key of the session.
    if args.playlist:
        text = fetch(session(), args.playlist)
        if not text:
            print('nie udało się pobrać playlisty')
            return 1
        print(f'playlista: {len(text)} B')
        for line in text.splitlines():
            if 'MOUFLON' not in line.upper():
                continue
            parts = line.strip().split(':')
            print('  TAG:', line[:200])
            if len(parts) < 5:
                continue
            pkey = parts[3]
            pdkey = next((p for p in parts[4:]
                          if len(p.strip()) == 16 and p.strip().isalnum()), None)
            if pdkey:
                print(f'  pkey: {pkey}  pdkey: {pdkey}')
                pairs[pkey] = pdkey
            else:
                print(f'  pkey: {pkey} (klucz deszyfrujący nie ma w tagu)')

    # The module of the player: the keys are encoded in it.
    if args.module or not pairs:
        s = session()
        origin, version = module_url(s)
        print(f'\nmoduł: {origin} wersja {version}')
        if origin and version:
            module = fetch(s, f'{origin}/{version}/main.js')
            print(f'main.js: {len(module)} B')
            pkey = find_pkey(module)
            print(f'pkey (jawny w kodzie): {pkey}')
            table = encoded_table(module)
            strings = decoded_strings(table)
            print(f'zakodowanych stringów: {len(table)}, odkodowanych: {len(strings)}')
            if pkey:
                index = module.find(pkey)
                context = module[max(0, index - 800):index + 800]
                used = [int(x) for x in re.findall(r'Rr\((\d+)\)', context)]
                print(f'indeksy Rr przy pkey: {used}')
                for number in used:
                    position = number - 254
                    if 0 <= position < len(table):
                        plain = decode_shifted(table[position])
                        print(f'  Rr({number}) -> {plain[:40]}')
                        if plain and plain != pkey and plain.isalnum() and 12 <= len(plain) <= 32:
                            pairs[pkey] = plain

    if pairs:
        if args.write:
            old = {}
            if os.path.exists(KEYS_FILE):
                try:
                    with open(KEYS_FILE) as handle:
                        old = json.load(handle)
                except Exception:
                    old = {}
            old.update(pairs)
            with open(KEYS_FILE, 'w') as handle:
                json.dump(old, handle, indent=2)
            print(f'\nzapisano {len(pairs)} par do {KEYS_FILE} (łącznie {len(old)})')
        else:
            print(f'\npar do zapisania (--write): {pairs}')
    else:
        print('\nnie znaleziono par — użyj --playlist z adresem playlisty kanału')
    return 0


if __name__ == '__main__':
    sys.exit(main())

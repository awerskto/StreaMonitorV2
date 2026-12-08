#!/usr/bin/env python3
"""Szuka klucza deszyfrujacego (pdkey) w plikach odtwarzacza MMP.

Mechanizm: klucz jest ukryty wsrod ciagow 16-znakowych w kodzie
odtwarzacza, a rozpoznacie go jedynie deszyfrowanie prawdziwego
fragmentu segmentu: poprawny klucz daje czytelny tekst, zly — smieci.

Uzycie:
    python3 tools/find_mouflon_key.py --playlist URL [--files PLIK ...]
"""
import argparse
import base64
import hashlib
import itertools
import re
import sys

import requests

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")
HEADERS = {"User-Agent": UA}
# 16-znakowe ciagi alfanumeryczne — kandydaci na klucz
CANDIDATE_RE = re.compile(r'(?<![A-Za-z0-9])([A-Za-z0-9]{16})(?![A-Za-z0-9])')


def decrypt_fragment(fragment: str, pdkey: str) -> bytes:
    """Odwracamy fragment, dekodujemy base64 i XOR-ujemy haszem SHA-256 klucza."""
    data = base64.b64decode(fragment[::-1] + '==')
    digest = hashlib.sha256(pdkey.encode('utf-8')).digest()
    return bytes(a ^ b for a, b in zip(data, itertools.cycle(digest)))


def playlist_tokens(url: str):
    """Zwraca (pkey, fragment) z playlisty odtwarzacza."""
    session = requests.Session()
    session.headers.update(HEADERS)
    text = session.get(url, timeout=25).text
    pkey = None
    for line in text.splitlines():
        if 'MOUFLON:PSCH' in line.upper():
            parts = line.split(':')
            if len(parts) >= 4:
                pkey = parts[3].strip()
        elif 'MOUFLON:URI' in line.upper():
            uri = line.split('MOUFLON:URI:', 1)[1].strip()
            parts = uri.split('_')
            if len(parts) >= 2:
                yield pkey, parts[-2]


def candidates(files):
    """Zbiera kandydatów na klucz ze wszystkich plikow odtwarzacza."""
    seen = set()
    for path in files:
        try:
            with open(path, errors='ignore') as handle:
                body = handle.read()
        except OSError:
            continue
        for match in CANDIDATE_RE.finditer(body):
            value = match.group(1)
            # ciagi wygladajace na skroty metod nie sa kluczami
            if re.fullmatch(r'[0-9a-f]{16}', value):
                continue
            if value not in seen:
                seen.add(value)
                yield value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--playlist', required=True,
                        help='adres playlisty wariantu z tagami MOUFLON')
    parser.add_argument('--files', nargs='*', default=[],
                        help='pliki odtwarzacza, w ktorych szukamy klucza')
    args = parser.parse_args()

    tokens = list(playlist_tokens(args.playlist))
    if not tokens:
        print('Brak tokenow MOUFLON w playliscie', file=sys.stderr)
        return 1
    pkey, fragment = tokens[0]
    print(f'pkey:   {pkey}')
    print(f'fragment: {fragment}')

    tried = 0
    for candidate in candidates(args.files):
        tried += 1
        try:
            plain = decrypt_fragment(fragment, candidate)
        except Exception:
            continue
        # poprawny klucz daje czytelny tekst drukovalny
        if not plain:
            continue
        try:
            text = plain.decode('utf-8')
        except UnicodeDecodeError:
            continue
        if all(0x21 <= ord(ch) <= 0x7e for ch in text):
            print(f'\n>>> ZNALEZIONY KLUCZ: {candidate}')
            print(f'    odszyfrowany fragment: {text}')
            print(f'    (przeszukano {tried} kandydatow)')
            return 0

    print(f'\nNie znaleziono klucza (przeszukano {tried} kandydatow)')
    return 1


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Jak długo żyje token sesji w chunklist Chaturbate.

Playlista jest zapisywana na dysk raz, a ffmpeg czyta ją w kółko. Token
sesji w adresach wygasa; odświeżacza odświeża go co
`PLAYLIST_REFRESH_INTERVAL` sekund. Ten skrypt sprawdza, po jakim
czasie chunklist z tokenem przestaje odpowiadać.
"""
import json
import os
import sys
import time
from urllib.parse import urljoin

import requests

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")
URL = "https://chaturbate.com/get_edge_hls_url_ajax/"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def session_for(proxy=None):
    session = requests.Session()
    session.headers.update({"User-Agent": UA, "X-Requested-With": "XMLHttpRequest"})
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    return session


def get_stream(room, proxy):
    session = session_for(proxy)
    try:
        d = session.post(URL, data={"room_slug": room, "bandwidth": "high"},
                         timeout=25).json()
    except Exception:
        return None
    if d.get("room_status") != "public" or not d.get("url"):
        return None
    return d["url"]


def variants(master_text, master_url):
    lines = master_text.splitlines()
    out = []
    for index, line in enumerate(lines):
        if not line.startswith('#EXT-X-STREAM-INF'):
            continue
        height = 0
        for part in line.split(','):
            if part.startswith('RESOLUTION='):
                try:
                    height = int(part.split('=')[1].split('x')[1])
                except (IndexError, ValueError):
                    height = 0
        if index + 1 < len(lines) and lines[index + 1].strip():
            out.append((height, urljoin(master_url, lines[index + 1].strip())))
    return out


def code_of(url, proxy):
    session = session_for(proxy)
    try:
        r = session.get(url, timeout=20, stream=True)
        status = r.status_code
        r.close()
        return status
    except Exception as e:
        return str(e)[:40]


def main():
    room = sys.argv[1] if len(sys.argv) > 1 else "rebeccaniksoon"
    proxies = json.load(open(os.path.join(ROOT, 'proxies.json')))
    pool = proxies.get('_pool', [])

    master = proxy = None
    for p in pool:
        master = get_stream(room, p)
        if master:
            proxy = p
            break
    if not master:
        print(f'{room}: nie nadaje przez żaden proxy')
        return

    session = session_for(proxy)
    text = session.get(master, timeout=25).text
    vs = variants(text, master)
    if not vs:
        print('brak wariantów')
        return
    height, chunklist = max(vs)
    print(f'kanał: {room} | proxy: {proxy} | wariant: {height}p')
    print(f'chunklist: {code_of(chunklist, proxy)} (200 = żyje)\n')

    started = time.time()
    for elapsed in range(0, 400, 20):
        code = code_of(chunklist, proxy)
        state = 'żyje' if code == 200 else f'zepsuty ({code})'
        print(f'  {elapsed:4d} s: {state}')
        if code != 200:
            print(f'\ntoken sesji umiera po {elapsed} s')
            return
        time.sleep(20)
    print('\ntoken żyje longer niż 400 s')


if __name__ == "__main__":
    main()

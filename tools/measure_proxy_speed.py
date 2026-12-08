#!/usr/bin/env python3
"""Mierzy przepustowość proxy tak, jak ffmpeg ją doświadcza.

ffmpeg nie pobiera jednego segmentu, tylko idzie za chunklistą: pyta o
najnowszy chunklist, otwiera segmenty i powtarza. To wymaga wielu
żądań HTTP, a przy wolnym proxy to one, a nie przepustowość, są
wąskim gardłem. Ten skrypt symuluje dokładnie ten tryb pracy i mówi,
który serwer nadaje się do długich nagrań.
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


def follow(chunklist_url, proxy, seconds=25):
    """Follow the chunklist like ffmpeg does and count the bytes."""
    session = session_for(proxy)
    total = 0
    requests_made = 0
    seen = set()
    started = time.time()
    current = chunklist_url
    while time.time() - started < seconds:
        try:
            text = session.get(current, timeout=12).text
            requests_made += 1
        except Exception:
            break
        urls = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith('#')]
        for segment in urls:
            if segment in seen:
                continue
            seen.add(segment)
            try:
                r = session.get(urljoin(current, segment), timeout=12, stream=True)
                for chunk in r.iter_content(65536):
                    total += len(chunk)
                r.close()
                requests_made += 1
            except Exception:
                pass
            if time.time() - started > seconds:
                break
    return total / max(0.1, time.time() - started), requests_made


def main():
    room = sys.argv[1] if len(sys.argv) > 1 else "rebeccaniksoon"
    height_wanted = int(sys.argv[2]) if len(sys.argv) > 2 else 540
    proxies = json.load(open(os.path.join(ROOT, 'proxies.json')))
    pool = proxies.get('_pool', [])

    results = []
    for proxy in pool:
        master = get_stream(room, proxy)
        if not master:
            print(f'  {proxy:34s} kanał nie nadaje')
            continue
        try:
            text = session_for(proxy).get(master, timeout=20).text
        except Exception:
            print(f'  {proxy:34s} master niedostępny')
            continue
        vs = variants(text, master)
        if not vs:
            continue
        # The variant of the wanted resolution, the smallest that is big
        # enough.
        chosen = None
        for height, url in sorted(vs, key=lambda v: abs(v[0] - height_wanted)):
            chosen = (height, url)
            break
        if not chosen:
            continue
        rate, count = follow(chosen[1], proxy, seconds=25)
        results.append((rate, proxy, chosen[0], count))
        print(f'  {proxy:34s} {rate/1024:8.1f} KiB/s  ({chosen[0]}p, {count} żądań)')

    results.sort(reverse=True)
    print('\nranking:')
    need = {240: 90, 360: 200, 540: 212, 720: 400}.get(height_wanted, 212)
    for rate, proxy, height, count in results:
        verdict = 'OK' if rate > need * 1024 else 'wolno'
        print(f'  {proxy:34s} {rate/1024:8.1f} KiB/s  {height}p  {verdict}')
    print(f'\nreal-time dla {height_wanted}p to ~{need} KiB/s')


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Przechwytuje klucz deszyfrujacy MOUFLON z prawdziwej przegladarki.

Odtwarzacz w przegladarce musi miec klucz, zeby odtworzyc segment.
My nie przechwytujemy nic z pamieci — obserwujemy tylko to, co
przechodzi przez siec i co da sie policzyc z tagu w playliscie.

Najprostsza droga: odtwarzacz sam probuje kluczy (moula) i my
obserwujemy, ktora playlista daje segment zamiast "Not Found".
Ale to za wolne.

Praktyczniej: przechwytujemy zadanie, ktore odtwarzacz wykonuje
dla segmentu, i porownujemy z tagiem.

Uzycie:
    python3 tools/capture_mouflon_key.py --nick NICK [--timeout 120]
"""
import argparse
import json
import re
import sys
import time

from playwright.sync_api import sync_playwright

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--nick', required=True, help='nick modelu')
    parser.add_argument('--timeout', type=int, default=120)
    parser.add_argument('--out', default='/tmp/opencode/captured_keys.json')
    args = parser.parse_args()

    captured = {'playlists': [], 'segments': [], 'console': []}

    with sync_playwright() as play:
        # headless-shell nie jest zainstalowane, ale pelny chromium jest
        browser = play.chromium.launch(
            headless=True,
            executable_path='/usr/bin/google-chrome',
            args=['--no-sandbox', '--autoplay-policy=no-user-gesture-required'],
        )
        context = browser.new_context(
            user_agent=UA,
            viewport={'width': 1280, 'height': 720},
        )
        page = context.new_page()

        def on_response(response):
            url = response.url
            if '.m3u8' in url:
                captured['playlists'].append(url)
            elif '.mp4' in url or '.m4s' in url:
                captured['segments'].append(url)

        page.on('response', on_response)
        page.on('console', lambda msg: captured['console'].append(msg.text[:200]))

        try:
            page.goto(f'https://stripchat.com/{args.nick}/',
                      wait_until='domcontentloaded', timeout=60000)
        except Exception as exc:
            print(f'strona: {exc}', file=sys.stderr)

        deadline = time.time() + args.timeout
        while time.time() < deadline:
            if len(captured['segments']) >= 3:
                break
            page.wait_for_timeout(2000)
            # ewentualnie klikamy "play"
            try:
                page.mouse.click(640, 400)
            except Exception:
                pass

        browser.close()

    print(f"playlisty: {len(captured['playlists'])}")
    for url in captured['playlists'][:6]:
        print('  P', url[:130])
    print(f"segmenty: {len(captured['segments'])}")
    for url in captured['segments'][:6]:
        print('  S', url[:130])

    with open(args.out, 'w') as handle:
        json.dump(captured, handle, indent=2)
    print(f'zapisano do {args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

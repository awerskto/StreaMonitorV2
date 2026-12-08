#!/usr/bin/env python3
"""Sprawdza, czy nagranie Chaturbate ma dzwiek na dzisiejszym CMAF/LL-HLS.

Chaturbate serwuje llhls.m3u8 — master, w ktorym audio jest osobnym
rendition (EXT-X-MEDIA). Trzeba wybrac wariant wideo i polaczyc go
z jego grupa audio, inaczej nagranie jest bez dzwieku.
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, '/home/opencode/DOcuments/start/StreaMonitor')
os.chdir('/home/opencode/DOcuments/start/StreaMonitor')

import requests

from streamonitor.sites.chaturbate import Chaturbate

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")


def public_room():
    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    rooms = session.get(
        "https://chaturbate.com/affiliates/api/onlinerooms/?format=json&wm=DkfRj",
        timeout=25).json()
    public = [r for r in rooms if r.get('current_show') == 'public']
    return public[0]['username'] if public else None


def main():
    nick = public_room()
    print(f'kanał: {nick}')
    bot = Chaturbate(nick)
    status = bot.getStatus()
    print(f'status: {status}')
    url = bot.lastInfo.get('url')
    print(f'url: {url[:110] if url else None}')

    if not url:
        print('brak url')
        return 1
    if 'llhls' not in url:
        print('to nie jest llhls/CMAF — inny przypadek')
        return 0

    # Token sesji jest jednorazowy: drugie pobranie tego samego URL-a
    # konczy sie bledem "session_duplicated". Master pobieramy wiec RAZ
    # i ten sam tekst podajemy implementacji.
    master = bot.session.get(url, headers=bot.headers, cookies=bot.cookies, timeout=20).text
    print(f'\n=== surowy master ({len(master)} B) ===')
    for line in master.splitlines():
        if line.startswith('#EXT-X-MEDIA') or line.startswith('#EXT-X-STREAM-INF'):
            print('  ', line[:190])

    # nasza implementacja - z tym samym tekstem mastera
    work = tempfile.mkdtemp(prefix='cbtest_')
    # outputFolder jest wlasnoscia (katalog pobierania), wiec podmieniamy
    # ja w module, zeby test nie pisal do katalogu nagran.
    import streamonitor.bot as botmod
    botmod.DOWNLOADS_DIR = work
    sources, variant_m3u8 = bot.getPlaylistVariants(m3u_data=master)
    print(f'\nwybranych wariantow: {len(sources)}')
    local = bot.getWantedResolutionPlaylist(url) if False else None
    # wybor wariantu robimy recznie na tym samym masterze
    local = bot.constructMasterPlaylist(url, sources[0]['url'], variant_m3u8,
                                        getattr(variant_m3u8.playlists[0].stream_info, 'audio', None))
    print(f'\n=== nasza lokalna playlista: {local} ===')
    if local and os.path.exists(local):
        with open(local) as handle:
            for line in handle.read().splitlines():
                print('  ', line[:190])
    else:
        print('  BRAK')
        return 1

    # ffmpeg: krotki test
    out = os.path.join(work, 'out.mp4')
    # lokalna playlista: bez -user_agent i -cookies (ffmpeg odrzuca te
    # opcje dla wejscia plikowego) - tak jak w streamonitor/downloaders/ffmpeg.py
    cmd = ['ffmpeg', '-nostdin', '-y', '-t', '12',
           '-max_reload', '20', '-seg_max_retry', '20', '-m3u8_hold_counters', '20',
           '-protocol_whitelist', 'file,https,tcp,tls,crypto,data',
           '-i', local, '-c:a', 'copy', '-c:v', 'copy', out]
    print('\n=== ffmpeg ===')
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    print('  kod:', proc.returncode)
    tail = [line for line in proc.stderr.splitlines() if 'Error' in line or 'error' in line]
    for line in tail[:6]:
        print('  ', line[:160])

    if os.path.exists(out):
        size = os.path.getsize(out)
        print(f'\nplik: {size} B')
        probe = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,codec_name',
             '-of', 'json', out], capture_output=True, text=True, timeout=60)
        try:
            streams = json.loads(probe.stdout).get('streams', [])
            print('strumienie:')
            for s in streams:
                print(f"   {s.get('codec_type'):5s} {s.get('codec_name')}")
            has_audio = any(s.get('codec_type') == 'audio' for s in streams)
            print(f'\nMA DZWIEK: {has_audio}')
            return 0 if has_audio else 2
        except Exception as exc:
            print('ffprobe:', exc, probe.stdout[:200])
    return 1


if __name__ == '__main__':
    sys.exit(main())

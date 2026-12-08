#!/usr/bin/env python3
"""Mierzy rozjazd dzwieku i obrazu na poczatku nagrania Chaturbate.

Chaturbate serwuje CMAF, w ktorym dzwiek i obraz sa osobnymi
rendition. Odtwarzacz musi je wyrównac, a na poczatku nagrania
wychodzi z tego, ze obraz stoi, a dzwiek dochodzi pozniej.

Nagranie robimy dokladnie tak, jak robi to aplikacja (ta sama lokalna
playlista, te same opcje ffmpeg), a potem liczymy roznice znacznikow
czasu miedzy sciezkami w kolejnych oknach czasu.

Uzycie:
    python3 tools/check_cb_sync.py [--seconds 90]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests

from streamonitor.sites.chaturbate import Chaturbate

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")


def public_room(max_seconds_online=None):
    """Publiczny kanal, najlepiej taki, ktory dopiero zaczyna.

    Pole "age" jest zwiadnione (wszyscy maja co najmniej 18 minut),
    ale "seconds_online" jest dokladne — po nim widac, ktory kanal
    wystartowal przed chwila.
    """
    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    rooms = session.get(
        "https://chaturbate.com/affiliates/api/onlinerooms/?format=json&wm=DkfRj",
        timeout=25).json()
    public = [r for r in rooms if r.get('current_show') == 'public']
    if not public:
        return None
    if max_seconds_online is None:
        return public[0]['username']
    fresh = [r for r in public
             if isinstance(r.get('seconds_online'), int)
             and r['seconds_online'] <= max_seconds_online]
    if not fresh:
        return None
    fresh.sort(key=lambda r: r['seconds_online'])
    return fresh[0]['username']


def packets(path):
    """Wszystkie znaczniki czasu obu sciezek."""
    out = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_packets', '-show_entries',
         'packet=stream_index,pts_time,duration_time', '-of', 'json', path],
        capture_output=True, text=True, timeout=300)
    data = json.loads(out.stdout)
    streams = {}
    for packet in data.get('packets', []):
        if packet.get('pts_time') in (None, 'N/A'):
            continue
        streams.setdefault(packet['stream_index'], []).append(float(packet['pts_time']))
    return streams


def analyse(streams):
    """Rozjazd w kolejnych oknach czasu (po 10 sekund)."""
    if len(streams) < 2:
        return None
    keys = sorted(streams)
    video = streams[keys[0]]
    audio = streams[keys[1]]
    if not video or not audio:
        return None
    start = min(video[0], audio[0])
    end = max(video[-1], audio[-1])

    windows = []
    t = start
    while t < end:
        high = t + 10
        # ostatni znacznik czasu kazdej sciezki w oknie
        v = [p for p in video if t <= p < high]
        a = [p for p in audio if t <= p < high]
        windows.append({
            'from': round(t - start, 1),
            'video': len(v),
            'audio': len(a),
            'video_end': round(v[-1] - start, 2) if v else None,
            'audio_end': round(a[-1] - start, 2) if a else None,
            # roznica miedzy ostatnim znacznikiem obu sciezek
            'offset': round(a[-1] - v[-1], 3) if (v and a) else None,
            # ile sekund opoznienia ma dzwiek wzgledem obrazu
            'audio_lag': round(v[-1] - a[-1], 3) if (v and a) else None,
        })
        t = high
    return windows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=int, default=90)
    parser.add_argument('--fresh', type=int, default=0,
                        help='tylko kanaly, ktore wlaczyly sie najwyzej '
                             'tyle sekund temu (0 = dowolny)')
    parser.add_argument('--mode', default='filtered',
                        choices=['filtered', 'all-audio', 'raw'],
                        help='filtered = tylko grupa audio wybranego wariantu '
                             '(obecne zachowanie), all-audio = wszystkie '
                             'rendycje audio (jak przed poprawka), '
                             'raw = caly master bez zmian')
    args = parser.parse_args()

    nick = public_room(args.fresh or None)
    if not nick:
        print('brak kanału')
        return 1
    print(f'kanał: {nick}')
    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    rooms = session.get(
        "https://chaturbate.com/affiliates/api/onlinerooms/?format=json&wm=DkfRj",
        timeout=25).json()
    for room in rooms:
        if room.get('username') == nick:
            print(f'  sekundy od startu: {room.get("seconds_online")}')
            break

    bot = Chaturbate(nick)
    bot.getStatus()
    url = bot.lastInfo.get('url')
    if not url:
        print('brak url')
        return 1

    # Token sesji jest jednorazowy: master pobieramy RAZ.
    master = bot.session.get(url, headers=bot.headers, cookies=bot.cookies, timeout=20).text
    print(f'master: {len(master)} B')

    import streamonitor.bot as botmod
    work = tempfile.mkdtemp(prefix='cbsync_')
    botmod.DOWNLOADS_DIR = work

    sources, variant_m3u8 = bot.getPlaylistVariants(m3u_data=master)
    audio_group = getattr(variant_m3u8.playlists[0].stream_info, 'audio', None)
    if args.mode == 'raw':
        # Caly master, wszystkie warianty i wszystkie rendycje audio.
        from urllib.parse import urljoin
        for playlist in variant_m3u8.playlists:
            playlist.uri = urljoin(url, playlist.uri)
        for media in variant_m3u8.media:
            media.uri = urljoin(url, media.uri)
        local = os.path.join(work, 'raw.m3u8')
        variant_m3u8.dump(local)
    elif args.mode == 'all-audio':
        # Wariant wybrany, ale WSZYSTKIE rendycje audio (tak bylo, zanim
        # przestaliśmy wyrzucać te, ktorych wariant nie uzywa).
        local = bot.constructMasterPlaylist(url, sources[0]['url'], variant_m3u8, None)
    else:
        local = bot.constructMasterPlaylist(url, sources[0]['url'], variant_m3u8, audio_group)
    print(f'lokalna playlista ({args.mode}): {local}')

    out = os.path.join(work, 'rec.mp4')
    cmd = ['ffmpeg', '-nostdin', '-y', '-t', str(args.seconds),
           '-max_reload', '20', '-seg_max_retry', '20', '-m3u8_hold_counters', '20',
           '-protocol_whitelist', 'file,https,tcp,tls,crypto,data',
           '-i', local, '-c:a', 'copy', '-c:v', 'copy',
           '-movflags', '+frag_keyframe', out]
    print(f'\nffmpeg przez {args.seconds} s ...')
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=args.seconds + 120)
    print(f'  kod: {proc.returncode}  plik: {os.path.getsize(out) if os.path.exists(out) else 0} B')

    if not os.path.exists(out) or os.path.getsize(out) < 1000:
        print('brak nagrania')
        for line in proc.stderr.splitlines()[-8:]:
            print('   ', line[:160])
        return 1

    streams = packets(out)
    print(f'\nścieżki: {len(streams)}')
    windows = analyse(streams)
    if not windows:
        print('nie da się policzyć rozjazdu')
        return 1

    print(f"\n{'okno':>8} {'pak. wideo':>11} {'pak. audio':>11} "
          f"{'koniec wideo':>13} {'koniec audio':>13} {'roznica':>10}")
    for w in windows:
        print(f"{w['from']:>8} {w['video']:>11} {w['audio']:>11} "
              f"{str(w['video_end']):>13} {str(w['audio_end']):>13} "
              f"{str(w['offset']):>10}")

    keys = sorted(streams)
    video, audio = streams[keys[0]], streams[keys[1]]
    print(f'\npoczatek wideo: {video[0]:.3f}   poczatek audio: {audio[0]:.3f}'
          f'   roznica: {audio[0] - video[0]:+.3f} s')
    print(f'koniec   wideo: {video[-1]:.3f}   koniec   audio: {audio[-1]:.3f}')
    print(f'dlugosc nagrania: {max(video[-1], audio[-1]) - min(video[0], audio[0]):.2f} s'
          f' (ffmpeg nagrywal {args.seconds} s)')
    # ile pakietow w pierwszych 3 sekundach - czy obraz od razu idzie
    for name, seq in (('wideo', video), ('audio', audio)):
        first = seq[0]
        count = sum(1 for p in seq if p < first + 3)
        print(f'  {name}: {count} pakietow w pierwszych 3 s od {first:.3f}')

    offsets = [w['offset'] for w in windows if w['offset'] is not None]
    if offsets:
        print(f'\nrozjazd na poczatku: {offsets[0]:+.3f} s')
        print(f'rozjazd na koncu:    {offsets[-1]:+.3f} s')
        print(f'najwiekszy rozjazd:  {max(offsets, key=abs):+.3f} s')
    return 0


if __name__ == '__main__':
    sys.exit(main())

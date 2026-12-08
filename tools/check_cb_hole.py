#!/usr/bin/env python3
"""Sprawdza, jak czesto nagranie Chaturbate zaczyna sie z dziura w obrazie.

Dziura (obraz stoi na poczatku, dzwiek leci) powstaje, gdy ffmpeg zacznie
od krawedzi zywej jednej z rendycji, a ich okna nie pokrywaja sie.
Nie jest to rozjazd: znaczniki czasu obu sciezek rozjezdzaja sie
najwyzej o ulamek sekundy.

Uzycie:
    python3 tools/check_cb_hole.py [--runs 10]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse

import requests

UA = ("Mozilla/5.0 (X11; Ubuntu; x86_64; rv:135.0) Gecko/20100101 Firefox/135.0")
HEADERS = {"User-Agent": UA, "X-Requested-With": "XMLHttpRequest"}


def pick_room(session):
    rooms = session.get(
        "https://chaturbate.com/affiliates/api/onlinerooms/?format=json&wm=DkfRj",
        timeout=30).json()
    public = [r for r in rooms if r.get('current_show') == 'public'
              and isinstance(r.get('seconds_online'), int)]
    public.sort(key=lambda r: r['seconds_online'])
    return public[0]['username'] if public else None


def local_master(session, url, work):
    """Playlista mastera jak w aplikacji: jeden wariant i jego grupa audio."""
    master = session.get(url, timeout=20).text
    base = url.rsplit('/', 1)[0] + '/'
    lines = [l for l in master.splitlines() if l.strip()]
    video = audio = None
    for i, line in enumerate(lines):
        if line.startswith('#EXT-X-STREAM-INF'):
            for nxt in lines[i + 1:]:
                if not nxt.startswith('#'):
                    video = urllib.parse.urljoin(base, nxt)
                    break
        if 'GROUP-ID="audio_aac_96"' in line:
            audio = urllib.parse.urljoin(base, re.search(r'URI="([^"]+)"', line).group(1))
    path = os.path.join(work, 'master.m3u8')
    with open(path, 'w') as handle:
        handle.write(
            '#EXTM3U\n#EXT-X-VERSION:6\n#EXT-X-INDEPENDENT-SEGMENTS\n'
            f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio_aac_96",NAME="a",DEFAULT=YES,'
            f'AUTOSELECT=YES,CHANNELS="2",URI="{audio}"\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=896000,RESOLUTION=640x360,FRAME-RATE=30.039,'
            'CODECS="avc1.42c01e,mp4a.40.2",AUDIO="audio_aac_96"\n'
            f'{video}\n')
    return path


def measure(path):
    probe = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_packets', '-show_entries',
         'packet=stream_index,pts_time', '-of', 'json', path],
        capture_output=True, text=True, timeout=300)
    streams = {}
    for packet in json.loads(probe.stdout).get('packets', []):
        if packet.get('pts_time') in (None, 'N/A'):
            continue
        streams.setdefault(packet['stream_index'], []).append(float(packet['pts_time']))
    keys = sorted(streams)
    if len(keys) < 2:
        return None
    video = sorted(streams[keys[0]])
    audio = sorted(streams[keys[1]])
    return {
        'luka': video[1] - video[0] if len(video) > 1 else 0.0,
        'offset_start': audio[0] - video[0],
        'offset_end': audio[-1] - video[-1],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=10)
    parser.add_argument('--seconds', type=int, default=8)
    args = parser.parse_args()

    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    work = tempfile.mkdtemp(prefix='cbhole2_')
    holes = []
    for run in range(args.runs):
        nick = pick_room(session)
        if not nick:
            print('brak kanału')
            break
        data = session.post("https://chaturbate.com/get_edge_hls_url_ajax/", headers=HEADERS,
                            data={"room_slug": nick, "bandwidth": "high"}, timeout=20).json()
        url = data.get('url')
        if not url:
            continue
        playlist = local_master(session, url, work)
        out = os.path.join(work, 'out.mp4')
        if os.path.exists(out):
            os.unlink(out)
        cmd = ['ffmpeg', '-nostdin', '-y', '-t', str(args.seconds),
               '-max_reload', '20', '-seg_max_retry', '20', '-m3u8_hold_counters', '20',
               '-protocol_whitelist', 'file,https,tcp,tls,crypto,data',
               '-i', playlist, '-c:a', 'copy', '-c:v', 'copy',
               '-movflags', '+frag_keyframe', out]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=200)
        if proc.returncode != 0 or not os.path.exists(out):
            print(f'{run + 1:2d}. {nick:20s} BLAD {proc.returncode}')
            continue
        info = measure(out)
        holes.append(info['luka'])
        print(f'{run + 1:2d}. {nick:20s} luka na poczatku {info["luka"]:6.3f} s | '
              f'rozjazd {info["offset_start"]:+.3f} -> {info["offset_end"]:+.3f} s')

    if holes:
        big = [h for h in holes if h > 0.2]
        print(f'\ndziura > 0,2 s: {len(big)} z {len(holes)} nagran')
        print(f'najwieksza dziura: {max(holes):.3f} s')
    return 0


if __name__ == '__main__':
    sys.exit(main())

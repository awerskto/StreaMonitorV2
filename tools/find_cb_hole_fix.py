#!/usr/bin/env python3
"""Szuka opcji ffmpeg, ktora usuwa dziure w obrazie na poczatku nagrania.

Chaturbate ma dwie rendycje (obraz i dzwiek) z roznymi oknami: chunklista
obrazu siega ~1 s dalej niz chunklista dzwieku. ffmpeg zaczyna od krawedzi
zywej i przez to pierwsza sekunda obrazu ginie.
"""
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


def master_for(session):
    rooms = session.get(
        "https://chaturbate.com/affiliates/api/onlinerooms/?format=json&wm=DkfRj",
        timeout=30).json()
    public = [r for r in rooms if r.get('current_show') == 'public'
              and isinstance(r.get('seconds_online'), int) and r['seconds_online'] > 600]
    public.sort(key=lambda r: r['seconds_online'])
    nick = public[0]['username']
    data = session.post("https://chaturbate.com/get_edge_hls_url_ajax/", headers=HEADERS,
                         data={"room_slug": nick, "bandwidth": "high"}, timeout=20).json()
    return nick, data['url']


def local_master(session, url, work):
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


def hole_of(path):
    """Najwieksza luka w obrazie na poczatku nagrania."""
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
    first_gap = video[1] - video[0] if len(video) > 1 else 0.0
    biggest = max((video[i + 1] - video[i] for i in range(len(video) - 1)), default=0.0)
    return {
        'poczatkowa_luka': first_gap,
        'najwieksza_luka': biggest,
        'roznica_poczatkow': audio[0] - video[0],
        'roznica_koncowa': audio[-1] - video[-1],
        'pakiety_wideo': len(video),
    }


OPTIONS = [
    ('domyslnie', []),
    ('-live_start_index 0', ['-live_start_index', '0']),
    ('-live_start_index 1', ['-live_start_index', '1']),
    ('-hls_flags independent_segments', ['-hls_flags', 'independent_segments']),
    ('-live_start_index 0 + independent_segments',
     ['-live_start_index', '0', '-hls_flags', 'independent_segments']),
    ('-max_delay 5000000', ['-max_delay', '5000000']),
]


def main():
    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    work = tempfile.mkdtemp(prefix='cbhole_')
    nick, url = master_for(session)
    print(f'kanał: {nick}')
    playlist = local_master(session, url, work)

    for label, extra in OPTIONS:
        out = os.path.join(work, 'out.mp4')
        if os.path.exists(out):
            os.unlink(out)
        cmd = ['ffmpeg', '-nostdin', '-y', '-t', '12',
               '-max_reload', '20', '-seg_max_retry', '20', '-m3u8_hold_counters', '20',
               '-protocol_whitelist', 'file,https,tcp,tls,crypto,data']
        cmd += extra
        cmd += ['-i', playlist, '-c:a', 'copy', '-c:v', 'copy',
                '-movflags', '+frag_keyframe', out]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if proc.returncode != 0 or not os.path.exists(out):
            print(f'{label:42s} -> BLAD {proc.returncode}')
            continue
        info = hole_of(out)
        print(f'{label:42s} -> poczatkowa luka {info["poczatkowa_luka"]:6.3f} s | '
              f'najwieksza {info["najwieksza_luka"]:6.3f} s | '
              f'roznica {info["roznica_poczatkow"]:+.3f} -> {info["roznica_koncowa"]:+.3f} s')
    return 0


if __name__ == '__main__':
    sys.exit(main())

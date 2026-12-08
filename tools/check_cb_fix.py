#!/usr/bin/env python3
"""Sprawdza, czy wyrównanie granic obu rendycji usuwa dziure na poczatku.

Numeracja segmentow jest niezależna w kazdej rendycji, a ffmpeg startuje
od segmentu "trzy od konca" okna. Dlatego oba demuxery startuja od
roznych momentow (uzywaja program date time, a nie numeru segmentu) i
na poczatku nagrania brakuje oko sekundy obrazu.

Rozwiazanie: podajemy ffmpegowi lokalne chunklisty, w ktorych granice
segmentow obu rendycji sie zgadzaja. Wtedy oba demuxery startuja od
tego samego momentu.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
from datetime import datetime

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


def parse_playlist(text, base):
    """Segmenty jako (PDT, absolutny URL)."""
    segments = []
    current = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('#EXT-X-PROGRAM-DATE-TIME:'):
            current = line.split(':', 1)[1].strip()
        elif line and not line.startswith('#'):
            segments.append((current, urllib.parse.urljoin(base, line)))
    return segments


def parse_map(text, base):
    m = re.search(r'#EXT-X-MAP:URI="([^"]+)"', text)
    return urllib.parse.urljoin(base, m.group(1)) if m else None


def build_local(text, base, segments, init_uri, work, name):
    """Lokalna chunklista: te same naglowki, tylko wybrane segmenty."""
    lines = []
    kept = {url for _, url in segments}
    current = None
    for line in text.splitlines():
        line = line.rstrip()
        if line.startswith('#EXT-X-PROGRAM-DATE-TIME:'):
            current = line
            lines.append(line)
            continue
        if line and not line.startswith('#'):
            if line not in kept:
                continue
            line = urllib.parse.urljoin(base, line)
        elif line.startswith('#EXT-X-MAP:'):
            line = re.sub(r'URI="[^"]+"', f'URI="{init_uri}"', line)
        elif line.startswith('#EXT-X-PART:'):
            # czesciowe segmenty maja wzgledny URI
            line = re.sub(r'URI="([^"]+)"',
                           lambda m: 'URI="%s"' % urllib.parse.urljoin(base, m.group(1)), line)
        lines.append(line)
    path = os.path.join(work, name)
    with open(path, 'w') as handle:
        handle.write('\n'.join(lines) + '\n')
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
        'duration': max(video[-1], audio[-1]) - min(video[0], audio[0]),
        'offset': audio[0] - video[0],
        'video_packets': len(video),
    }


def main():
    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    work = tempfile.mkdtemp(prefix='cbfix_')
    nick = pick_room(session)
    print(f'kanał: {nick}')

    data = session.post("https://chaturbate.com/get_edge_hls_url_ajax/", headers=HEADERS,
                        data={"room_slug": nick, "bandwidth": "high"}, timeout=20).json()
    url = data['url']
    master = session.get(url, timeout=20).text
    base = url.rsplit('/', 1)[0] + '/'
    lines = [l for l in master.splitlines() if l.strip()]
    video_url = audio_url = None
    for i, line in enumerate(lines):
        if line.startswith('#EXT-X-STREAM-INF'):
            for nxt in lines[i + 1:]:
                if not nxt.startswith('#'):
                    video_url = urllib.parse.urljoin(base, nxt)
                    break
        if 'GROUP-ID="audio_aac_96"' in line:
            audio_url = urllib.parse.urljoin(base, re.search(r'URI="([^"]+)"', line).group(1))

    vtext = session.get(video_url, timeout=20).text
    atext = session.get(audio_url, timeout=20).text
    vsegs = parse_playlist(vtext, base)
    asegs = parse_playlist(atext, base)

    # wspolna granica: pozniejszy z dwoch poczatkow, zeby obie listy
    # zaczynaly sie w tym samym momencie
    def pdt(value):
        return datetime.fromisoformat(value) if value else None
    first_v = pdt(vsegs[0][0])
    first_a = pdt(asegs[0][0])
    common = max(first_v, first_a)
    print(f'wspolna granica: {common}')

    vsel = [(p, u) for p, u in vsegs if pdt(p) >= common]
    asel = [(p, u) for p, u in asegs if pdt(p) >= common]
    print(f'segmentow wideo: {len(vsel)} (z {len(vsegs)}), audio: {len(asel)} (z {len(asegs)})')

    vpath = build_local(vtext, base, vsel, parse_map(vtext, base), work, 'video.m3u8')
    apath = build_local(atext, base, asel, parse_map(atext, base), work, 'audio.m3u8')
    print(f'  video.m3u8: {len(vsel)} segmentow, audio.m3u8: {len(asel)} segmentow')

    playlist = os.path.join(work, 'master.m3u8')
    with open(playlist, 'w') as handle:
        handle.write(
            '#EXTM3U\n#EXT-X-VERSION:6\n#EXT-X-INDEPENDENT-SEGMENTS\n'
            f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio_aac_96",NAME="a",DEFAULT=YES,'
            f'AUTOSELECT=YES,CHANNELS="2",URI="file://{apath}"\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=896000,RESOLUTION=640x360,FRAME-RATE=30.039,'
            'CODECS="avc1.42c01e,mp4a.40.2",AUDIO="audio_aac_96"\n'
            f'file://{vpath}\n')

    for label, source in (('lokalne chunklisty', playlist),):
        out = os.path.join(work, 'out.mp4')
        if os.path.exists(out):
            os.unlink(out)
        cmd = ['ffmpeg', '-nostdin', '-y', '-t', '20',
               '-max_reload', '20', '-seg_max_retry', '20', '-m3u8_hold_counters', '20',
               '-protocol_whitelist', 'file,https,tcp,tls,crypto,data',
               '-i', source, '-c:a', 'copy', '-c:v', 'copy',
               '-movflags', '+frag_keyframe', out]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=200)
        if proc.returncode != 0:
            print(f'{label}: BLAD {proc.returncode}')
            for line in proc.stderr.splitlines()[-5:]:
                print('   ', line[:140])
            continue
        info = measure(out)
        print(f'{label}: luka {info["luka"]:.3f} s | dlugosc {info["duration"]:.2f} s | '
              f'rozjazd {info["offset"]:+.3f} s | pakietow wideo {info["video_packets"]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

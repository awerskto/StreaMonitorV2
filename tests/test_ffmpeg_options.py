"""Testy zmian w pobieraniu (ffmpeg).

Trzy rzeczy:
  - opcje demuxera HLS tylko dla wejscia HLS (AmateurTV podaje
    progresywny fMP4 i ffmpeg odrzuca te opcje),
  - +frag_keyframe zamiast +empty_moov (nagrywanie przerwane ma byc
    odtwarzalne, a strumienie ADTS AAC maja trafiac do mp4),
  - watchdog zatrzymujacy nagranie, ktore przestalo robic postepy.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from streamonitor.downloaders import ffmpeg as ffmpeg_module


class _FakeBot:
    """Minimalny bot: buduje polecenie i uruchamia ffmpeg."""

    def __init__(self, tmp_path):
        self.headers = {'User-Agent': 'test-agent'}
        self.cookies = None
        self.proxy = None
        self.logger = _Logger()
        self.stopDownload = None
        self.tmp_path = tmp_path

    def getVideo(self, url, filename):
        return ffmpeg_module.getVideoFfmpeg(self, url, filename)


class _Logger:
    def __init__(self):
        self.errors = []

    def error(self, message):
        self.errors.append(message)

    def warn(self, message):
        pass

    def info(self, message):
        pass

    def debug(self, message):
        pass


def _command_for(monkeypatch, tmp_path, url):
    """Buduje polecenie ffmpeg bez uruchamiania go."""
    captured = {}

    def fake_popen(*args, **kwargs):
        captured['cmd'] = args[0] if args else kwargs.get('args')
        raise SystemExit(0)

    monkeypatch.setattr(ffmpeg_module.subprocess, 'Popen', fake_popen)
    bot = _FakeBot(tmp_path)
    try:
        ffmpeg_module.getVideoFfmpeg(bot, url, str(tmp_path / 'out.mp4'))
    except SystemExit:
        pass
    return captured.get('cmd', [])


def testHlsOptionsOnlyForHlsInput(monkeypatch, tmp_path):
    """Opcje demuxera HLS psuja wejscie, ktore nie jest HLS."""
    monkeypatch.setattr(ffmpeg_module, 'SEGMENT_TIME', None)
    monkeypatch.setattr(ffmpeg_module, 'FFMPEG_STALL_TIMEOUT', 0)

    hls = _command_for(monkeypatch, tmp_path, 'https://example.com/stream.m3u8')
    assert '-max_reload' in hls
    assert '-m3u8_hold_counters' in hls

    # progresywny plik (AmateurTV podaje taki)
    plain = _command_for(monkeypatch, tmp_path, 'https://example.com/live.mp4?variant=720')
    assert '-max_reload' not in plain
    assert '-m3u8_hold_counters' not in plain
    assert '-i' in plain


def testFfmpegRefusesHlsOptionsForPlainInput(tmp_path):
    """Sam ffmpeg odrzuca te opcje dla wejscia nie-HLS."""
    source = tmp_path / 'src.mp4'
    subprocess.run(
        ['ffmpeg', '-y', '-f', 'lavfi', '-i', 'testsrc=duration=1:size=64x64:rate=10',
         '-c:v', 'libx264', str(source)],
        capture_output=True, timeout=120)
    if not source.exists():
        return  # ffmpeg without libx264
    broken = subprocess.run(
        ['ffmpeg', '-nostdin', '-y', '-max_reload', '20', '-seg_max_retry', '20',
         '-m3u8_hold_counters', '20', '-i', str(source), '-c', 'copy',
         str(tmp_path / 'out.mp4')],
        capture_output=True, text=True, timeout=120)
    good = subprocess.run(
        ['ffmpeg', '-nostdin', '-y', '-i', str(source), '-c', 'copy',
         str(tmp_path / 'out2.mp4')],
        capture_output=True, text=True, timeout=120)
    assert 'not found' in broken.stderr
    assert good.returncode == 0


def testMp4IsFragmentedWithoutEmptyMoov(monkeypatch, tmp_path):
    """+empty_moov wylacza filtr aac_adtstoasc, wiec go nie uzywamy."""
    monkeypatch.setattr(ffmpeg_module, 'SEGMENT_TIME', None)
    monkeypatch.setattr(ffmpeg_module, 'CONTAINER', 'mp4')
    monkeypatch.setattr(ffmpeg_module, 'FFMPEG_STALL_TIMEOUT', 0)

    cmd = _command_for(monkeypatch, tmp_path, 'https://example.com/stream.m3u8')
    flags = cmd[cmd.index('-movflags') + 1]
    assert flags == '+frag_keyframe'
    assert 'empty_moov' not in flags


def testSegmentedOutputIsNotFragmented(monkeypatch, tmp_path):
    """Tryb segmentow pisze pliki sam i nie potrzebuje movflags."""
    monkeypatch.setattr(ffmpeg_module, 'SEGMENT_TIME', 300)
    monkeypatch.setattr(ffmpeg_module, 'CONTAINER', 'mp4')
    monkeypatch.setattr(ffmpeg_module, 'FFMPEG_STALL_TIMEOUT', 0)

    cmd = _command_for(monkeypatch, tmp_path, 'https://example.com/stream.m3u8')
    assert '-movflags' not in cmd
    assert '-f' in cmd and 'segment' in cmd


def testStalledRecordingIsStopped(monkeypatch, tmp_path):
    """Nagranie, ktore nie pisze, jest zatrzymane."""
    monkeypatch.setattr(ffmpeg_module, 'SEGMENT_TIME', None)
    monkeypatch.setattr(ffmpeg_module, 'FFMPEG_STALL_TIMEOUT', 1)

    class _FakeProcess:
        """Proces, ktory zyje, ale nic nie pisze."""

        def __init__(self):
            self.returncode = None
            self.stopped = False

        def poll(self):
            return 0 if self.stopped else None

        def wait(self, timeout=None):
            time.sleep(0.2)
            raise ffmpeg_module.subprocess.TimeoutExpired('ffmpeg', timeout)

        def communicate(self, data=None, timeout=None):
            self.stopped = True
            return (b'', b'')

    process = _FakeProcess()
    monkeypatch.setattr(ffmpeg_module.subprocess, 'Popen',
                        lambda *args, **kwargs: process)

    bot = _FakeBot(tmp_path)
    output = str(tmp_path / 'stalled.mp4')
    # plik istnieje, ale nie rośnie
    with open(output, 'wb') as handle:
        handle.write(b'x' * 100)

    started = time.monotonic()
    ok = ffmpeg_module.getVideoFfmpeg(bot, 'https://example.com/stream.m3u8', output)
    took = time.monotonic() - started

    # watchdog powinien zatrzymać nagranie i zgłosić błąd
    assert ok is False
    assert any('stalled' in message for message in bot.logger.errors)
    assert took < 30

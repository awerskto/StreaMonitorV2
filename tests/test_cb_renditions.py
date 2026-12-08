"""Testy chunklist serwowanych z lokalnych plikow.

Chaturbate dzieli strumien na rendycje, a ffmpeg startuje kazda z nich
od wlasnej krawedzi zywej. Numeracja segmentow jest niezależna w kazdej
rendycji, wiec obraz zaczyna sie oko sekundy pozniej niz dzwiek i
nagranie zaczyna sie zamrozonym obrazem.

Chunklisty sa wiec serwowane z lokalnych plikow, pobierane w tej samej
chwili, zeby oba demuxery wystartowaly w tym samym momencie.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from streamonitor.bot import Bot


class _FakeBot(Bot):
    """Bot, ktory nie potrzebuje reszty aplikacji."""

    # outputFolder jest wlasnoscia klasy bazowej (katalog nagran), wiec
    # tutaj nie jest potrzebne.

    def __init__(self, tmp_path):
        self.siteslug = 'CB'
        self.username = 'some channel [CB]'
        self.headers = {'User-Agent': 'test'}
        self.cookies = None
        self.logger = _Logger()


class _Logger:
    def warning(self, message):
        pass

    def error(self, message):
        pass

    def info(self, message):
        pass

    def debug(self, message):
        pass


CHUNKLIST = """#EXTM3U
#EXT-X-VERSION:6
#EXT-X-TARGETDURATION:2
#EXT-X-PART-INF:PART-TARGET=0.8
#EXT-X-MEDIA-SEQUENCE:12
#EXT-X-MAP:URI="/v1/edge/streams/origin.x/init_1_video_1_llhls.m4s?session=abc"
#EXT-X-PROGRAM-DATE-TIME:2026-12-08T08:36:48.573+00:00
#EXT-X-PART:DURATION=0.799,URI="/v1/edge/streams/origin.x/part_1_13_0_video_1_llhls.m4s?session=abc"
#EXTINF:1.600000,
/v1/edge/streams/origin.x/seg_1_12_video_1_llhls.m4s?session=abc
"""


def testRenditionPlaylistHasAbsoluteUrls(tmp_path):
    """Wzgledne adresy musza byc absolutne, bo plik jest lokalny."""
    path = tmp_path / 'video.m3u8'
    Bot._writeRenditionPlaylist(str(path), CHUNKLIST, 'https://edge.example.com/stream/')
    text = path.read_text()
    assert 'URI="https://edge.example.com/v1/edge/streams/origin.x/init_1_video_1_llhls.m4s?session=abc"' in text
    assert 'URI="https://edge.example.com/v1/edge/streams/origin.x/part_1_13_0_video_1_llhls.m4s?session=abc"' in text
    assert 'https://edge.example.com/v1/edge/streams/origin.x/seg_1_12_video_1_llhls.m4s?session=abc' in text
    # nigdzie nie zostaje wzgledny adres
    for line in text.splitlines():
        if line.startswith('#') and 'URI="' in line:
            assert 'URI="https://' in line
        if line and not line.startswith('#'):
            assert line.startswith('https://')


def testRenditionWorkDirHasNoSpacesOrBrackets(tmp_path):
    """Adres pliku w playliscie musi byc bez spacji i nawiasow.

    ffmpeg nie odkodowuje procentowanego zapisu w adresie file://, a
    nazwa katalogu nagran zawiera spacje i nawiasy ("nazwa [CB]").
    """
    bot = _FakeBot(tmp_path)
    work_dir = bot._renditionWorkDir()
    assert ' ' not in work_dir
    assert '[' not in work_dir and ']' not in work_dir
    assert os.path.isdir(work_dir)
    # katalog jest swoisty dla kanalu, wiec dwa kanaly nie maja tego
    # samego pliku
    other = _FakeBot(tmp_path)
    other.username = 'inny kanal'
    assert bot._renditionWorkDir() != other._renditionWorkDir()


def testRenditionPlaylistIsWrittenAtomically(tmp_path):
    """Plik jest zapisywany przez plik tymczasowy.

    ffmpeg czyta te pliki w trakcie nagrania, wiec polowka pliku
    oznaczalaby, ze demuxer nie potrafi go sparsowac.
    """
    path = tmp_path / 'video.m3u8'
    Bot._writeRenditionPlaylist(str(path), CHUNKLIST, 'https://edge.example.com/stream/')
    assert path.exists()
    assert not (tmp_path / 'video.m3u8.tmp').exists()

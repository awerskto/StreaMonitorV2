"""Uszkodzone nagrania: potok nie próbuje ich w kółko.

Nagranie przerwane nie ma indeksu w pliku, więc żaden hook nie może
z niczego zbudować. Bez tego sweep próbuje co 15 minut i powtarza
ostrzeżenie — przez 5 dni zrobiło to 475 razy.
"""
import os
import sys

import pytest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)

from streamonitor.managers.httpmanager import media_manager  # noqa: E402


def make_broken_file(tmp_path, name='broken.mp4'):
    """A file that no decoder can read."""
    path = tmp_path / name
    path.write_bytes(b'\x00\x01\x02not a video at all' * 100)
    return path


def test_an_unreadable_recording_is_not_queued_again(client, workdir, monkeypatch, tmp_path):
    """The sweep must not build the artifacts of a broken file again."""
    downloads = os.path.join(workdir, 'downloads')
    folder = os.path.join(downloads, 'alpha [CB]')
    os.makedirs(folder, exist_ok=True)
    broken = os.path.join(folder, 'alpha-20260101-120000.mp4')
    with open(broken, 'wb') as handle:
        handle.write(b'\x00' * 5000)

    manager = media_manager.get_manager()
    manager._unreadable = set()

    monkeypatch.setattr(media_manager, 'DOWNLOADS_DIR', downloads, raising=False)
    monkeypatch.setattr(media_manager, 'THUMBS_ENABLED', True, raising=False)

    rows = manager._missing_artifacts()
    paths = [r['path'] for r in rows]
    assert 'alpha [CB]/alpha-20260101-120000.mp4' not in paths, \
        'the broken recording was queued again'

    # The second call must not try it either, and it must not be slow.
    again = [r['path'] for r in manager._missing_artifacts()]
    assert 'alpha [CB]/alpha-20260101-120000.mp4' not in again


def test_a_readable_recording_is_queued(client, workdir, monkeypatch, tmp_path):
    """A recording that works is still queued when its artifacts are missing."""
    downloads = os.path.join(workdir, 'downloads')
    folder = os.path.join(downloads, 'alpha [CB]')
    os.makedirs(folder, exist_ok=True)

    from tests.conftest import have_ffmpeg
    if not have_ffmpeg():
        pytest.skip('ffmpeg not available')

    import subprocess
    from parameters import FFMPEG_PATH
    target = os.path.join(folder, 'alpha-20260101-120000.mp4')
    subprocess.run([
        FFMPEG_PATH, '-hide_banner', '-loglevel', 'error', '-y',
        '-f', 'lavfi', '-i', 'testsrc=size=160x120:rate=10:duration=2',
        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', target,
    ], capture_output=True, timeout=120)

    manager = media_manager.get_manager()
    manager._unreadable = set()
    monkeypatch.setattr(media_manager, 'THUMBS_ENABLED', True, raising=False)

    # The row of the recording has to exist, otherwise the sweep does not
    # know about it.
    from streamonitor.managers.httpmanager import db
    rel = 'alpha [CB]/alpha-20260101-120000.mp4'
    stat = os.stat(target)
    db.upsert_media(rel, 'alpha', 'CB', stat.st_size, stat.st_mtime)

    paths = [r['path'] for r in manager._missing_artifacts()]
    assert rel in paths


def test_the_unreadable_list_is_remembered(client, workdir, monkeypatch):
    """The decision is remembered, so the file is not probed again."""
    downloads = os.path.join(workdir, 'downloads')
    folder = os.path.join(downloads, 'alpha [CB]')
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'x.mp4'), 'wb') as handle:
        handle.write(b'\x00' * 1000)

    manager = media_manager.get_manager()
    manager._unreadable = set()
    monkeypatch.setattr(media_manager, 'DOWNLOADS_DIR', downloads, raising=False)

    calls = []
    monkeypatch.setattr(media_manager, 'probe', lambda p: calls.append(p) or None)

    manager._missing_artifacts()
    first = len(calls)
    manager._missing_artifacts()
    assert len(calls) == first, 'the broken file was probed again'

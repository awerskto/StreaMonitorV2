"""The disk budget and the cleanup of the recording processes."""

import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from streamonitor import disk_budget, orphan_cleanup, single_instance  # noqa: E402


def _make_tree(tmp_path, sizes):
    """Create files of the given sizes and return their directory."""
    root = tmp_path / 'downloads'
    root.mkdir()
    for name, size in sizes.items():
        with open(root / name, 'wb') as handle:
            handle.write(b'x' * size)
    return root


def test_directory_size_counts_the_files(tmp_path):
    root = _make_tree(tmp_path, {'a.mp4': 100, 'b.mp4': 250})
    assert disk_budget.directory_size(root) == 350


def test_budget_exceeded_when_the_size_is_over_the_limit(tmp_path):
    root = _make_tree(tmp_path, {'a.mp4': 2 * 1024 * 1024})
    with mock.patch.object(disk_budget, 'MAX_DISK_GB', 0.001):  # ~1 MB
        with mock.patch.object(disk_budget, 'DOWNLOADS_DIR', str(root)):
            disk_budget.reset_cache()
            assert disk_budget.budget_exceeded() is True
            assert disk_budget.budget_used_percent() >= 100


def test_budget_off_when_it_is_zero(tmp_path):
    root = _make_tree(tmp_path, {'a.mp4': 10 * 1024 * 1024})
    with mock.patch.object(disk_budget, 'MAX_DISK_GB', 0):
        with mock.patch.object(disk_budget, 'DOWNLOADS_DIR', str(root)):
            disk_budget.reset_cache()
            assert disk_budget.budget_exceeded() is False


def test_the_cache_is_reused_until_it_expires(tmp_path):
    root = _make_tree(tmp_path, {'a.mp4': 100})
    with mock.patch.object(disk_budget, 'DOWNLOADS_DIR', str(root)):
        disk_budget.reset_cache()
        assert disk_budget.directory_size() == 100
        (root / 'b.mp4').write_bytes(b'x' * 500)
        # The cached value is still returned, the tree is not walked again.
        assert disk_budget.directory_size() == 100
        disk_budget.reset_cache()
        assert disk_budget.directory_size() == 600


def test_sweep_kills_only_the_recordings_of_this_installation(tmp_path):
    downloads = tmp_path / 'downloads'
    downloads.mkdir()
    other = tmp_path / 'other'
    other.mkdir()

    def fake_proc(pid, cmdline, cwd):
        class Handle:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return cmdline.encode()
        return mock.patch.object(orphan_cleanup, '_cmdline', lambda p: cmdline), \
            mock.patch.object(orphan_cleanup, '_cwd', lambda p: cwd)

    killed = []
    with mock.patch.object(orphan_cleanup, 'DOWNLOADS_DIR', str(downloads)):
        with mock.patch('os.listdir', return_value=['111', '222']):
            with mock.patch.object(orphan_cleanup, '_cmdline', side_effect=[
                    f'ffmpeg\x00-i\x00{downloads}/x/.playlist.m3u8\x00',
                    f'ffmpeg\x00-i\x00{other}/y/.playlist.m3u8\x00',
            ]):
                with mock.patch.object(orphan_cleanup, '_cwd', side_effect=[str(tmp_path), str(other)]):
                    with mock.patch('os.kill', side_effect=lambda pid, sig: killed.append(pid)):
                        result = orphan_cleanup.sweep_orphan_ffmpeg()
    assert result == [111]
    assert killed == [111]


def test_the_instance_lock_is_exclusive():
    assert single_instance.acquire('test-lock') is True
    other = single_instance
    # A second lock on the same file is refused while the first is held.
    with mock.patch.object(other, '_lock_handle', None):
        import fcntl
        import tempfile
        path = os.path.join(tempfile.gettempdir(), 'strea-lock-test.lock')
        handle = open(path, 'w')
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            assert single_instance.acquire('test-lock') is False
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
            handle.close()
    single_instance.release()


def test_the_free_space_limit_in_gigabytes():
    with mock.patch.object(disk_budget, 'MIN_FREE_DISK_GB', 10):
        with mock.patch.object(disk_budget, 'free_space_percent', return_value=99.0):
            with mock.patch.object(disk_budget, 'free_space_bytes', return_value=5 * 1024 ** 3):
                assert disk_budget.space_good() is False
            with mock.patch.object(disk_budget, 'free_space_bytes', return_value=20 * 1024 ** 3):
                assert disk_budget.space_good() is True


def test_the_percentage_limit_still_applies():
    with mock.patch.object(disk_budget, 'MIN_FREE_DISK_GB', 0):
        with mock.patch.object(disk_budget, 'free_space_percent', return_value=1.0):
            with mock.patch.object(disk_budget, 'free_space_bytes', return_value=200 * 1024 ** 3):
                assert disk_budget.space_good() is False

"""Disk budget: how much space the recordings may use.

The free space of the volume is the last line of defence: a long session
with many channels writes gigabytes per hour and fills the disk before the
detector notices. A budget on the size of the downloads directory stops the
recordings while there is still room on the disk.
"""

import os
import shutil
import time

from parameters import DOWNLOADS_DIR, MAX_DISK_GB, MIN_FREE_DISK_GB, MIN_FREE_DISK_PERCENT

# How long the size of the downloads directory is reused. Walking the tree
# on every check would be wasteful with thousands of segments.
_SIZE_CACHE_TTL = 60

_size_cache = {'at': 0.0, 'value': 0}


def _downloads_root():
    if os.path.isdir(DOWNLOADS_DIR):
        return DOWNLOADS_DIR
    return '.'


def directory_size(path=None):
    """The size of the downloads directory in bytes."""
    root = path or _downloads_root()
    now = time.time()
    if path is None and now - _size_cache['at'] < _SIZE_CACHE_TTL:
        return _size_cache['value']
    total = 0
    for current, dirs, files in os.walk(root):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(current, name))
            except OSError:
                pass
    if path is None:
        _size_cache['at'] = now
        _size_cache['value'] = total
    return total


def reset_cache():
    """Forget the cached size, e.g. after a recording was removed."""
    _size_cache['at'] = 0.0
    _size_cache['value'] = 0


def budget_bytes():
    """The budget in bytes; 0 means that the budget is switched off."""
    if MAX_DISK_GB <= 0:
        return 0
    return int(MAX_DISK_GB * 1024 ** 3)


def budget_exceeded():
    """True when the recordings use more space than the budget allows."""
    limit = budget_bytes()
    if not limit:
        return False
    return directory_size() > limit


def budget_used_percent():
    """How much of the budget is used, in percent."""
    limit = budget_bytes()
    if not limit:
        return 0.0
    return min(100.0, directory_size() * 100.0 / limit)


def free_space_percent():
    usage = shutil.disk_usage(_downloads_root())
    return usage.free / usage.total * 100


def free_space_bytes():
    return shutil.disk_usage(_downloads_root()).free


def space_good():
    """True when there is still room for the recordings to grow.

    Two limits apply: the free space of the volume (in percent) and the
    free space in gigabytes. Both have to be satisfied.
    """
    if free_space_percent() <= MIN_FREE_DISK_PERCENT:
        return False
    if MIN_FREE_DISK_GB > 0 and free_space_bytes() < MIN_FREE_DISK_GB * 1024 ** 3:
        return False
    return True

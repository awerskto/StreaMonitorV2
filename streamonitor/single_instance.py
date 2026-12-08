"""Only one instance of the application may run at a time.

Two instances record the same channels: the files are written twice and the
disk fills twice as fast. The lock is held by the process, so it is
released as soon as the application dies.
"""

import fcntl
import os
import tempfile

_lock_handle = None


def acquire(identity='default'):
    """Take the lock. Returns True when it was free."""
    global _lock_handle
    if _lock_handle is not None:
        return True
    path = os.path.join(tempfile.gettempdir(), f'streamonitor-{identity}.lock')
    try:
        handle = open(path, 'w')
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            handle.close()
        except Exception:
            pass
        return False
    try:
        handle.write(str(os.getpid()))
        handle.flush()
    except Exception:
        pass
    _lock_handle = handle
    return True


def release():
    global _lock_handle
    if _lock_handle is None:
        return
    try:
        fcntl.flock(_lock_handle, fcntl.LOCK_UN)
        _lock_handle.close()
    except Exception:
        pass
    _lock_handle = None

"""Cleanup of the recording processes of a previous run.

An application that was killed (SIGKILL, a reboot of the host) leaves its
ffmpeg children behind. They keep writing to the disk with nobody watching
the free space, and that is how the disk of a session gets filled.
"""

import os
import signal

from parameters import DOWNLOADS_DIR


def _cmdline(pid):
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as handle:
            return handle.read().decode('utf-8', 'replace')
    except OSError:
        return ''


def _cwd(pid):
    try:
        return os.readlink(f'/proc/{pid}/cwd')
    except OSError:
        return ''


def sweep_orphan_ffmpeg(log=None):
    """Kill every ffmpeg that writes into our downloads directory.

    Only the processes that belong to this installation are touched: their
    command line names our downloads folder and they run in our working
    directory.
    """
    ours = os.path.abspath(DOWNLOADS_DIR)
    here = os.path.abspath(os.getcwd())
    killed = []
    for entry in os.listdir('/proc'):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == os.getpid():
            continue
        cmdline = _cmdline(pid)
        if not cmdline or 'ffmpeg' not in cmdline:
            continue
        parts = cmdline.split('\0')
        # The binary is the first argument, the rest are its options.
        if 'ffmpeg' not in os.path.basename(parts[0] or ''):
            continue
        absolute = ours in cmdline
        relative = os.path.basename(ours) in cmdline and _cwd(pid) == here
        if not (absolute or relative):
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            killed.append(pid)
        except OSError:
            continue
    if killed and log:
        log.warning('Killed the recording processes of a previous run: '
                    + ', '.join(str(pid) for pid in killed))
    return killed

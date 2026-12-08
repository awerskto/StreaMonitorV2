import errno
import glob
import os
import signal
import subprocess
import sys
import time

import requests.cookies
from threading import Thread
from parameters import DEBUG, SEGMENT_TIME, CONTAINER, FFMPEG_PATH, FFMPEG_READRATE, \
    PLAYLIST_REFRESH_INTERVAL, FFMPEG_STALL_TIMEOUT, RENDITION_REFRESH_INTERVAL


def _prepare_pdeathsig():
    """A callable that arms the "die with the parent" flag in the child.

    The recording process must not outlive the application: an orphan keeps
    writing to the disk and fills it up. PR_SET_PDEATHSIG makes the kernel
    send SIGTERM to the child as soon as the parent dies. The library is
    loaded before the fork, so the callable itself does nothing but call
    into it.
    """
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong,
                                ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]

        def arm():
            libc.prctl(1, signal.SIGTERM, 0, 0, 0)  # PR_SET_PDEATHSIG
        return arm
    except Exception:
        return None


def _kill_group(process):
    """Kill the whole process group of the recording process."""
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except Exception:
            pass


def getVideoFfmpeg(self, url, filename):
    cmd = [FFMPEG_PATH]

    # ffmpeg reads the keyboard from the standard input. The pipe of the
    # process is closed when the thread that started it is gone, and ffmpeg
    # then quits with "command received. Exiting." — the recording dies after
    # a minute or two. The flag switches the interaction off.
    cmd.append('-nostdin')

    # -user_agent is an HTTP protocol option. ffmpeg only accepts it when the
    # top-level input is http(s). When the input is a local master playlist
    # (file://), ffmpeg errors with "Option user_agent not found" and exits
    # code 8 before fetching anything. The HLS demuxer will use a default UA
    # for segment requests in that case, which CB/etc. accept.
    input_is_http = isinstance(url, str) and url.startswith(('http://', 'https://'))
    input_is_local = not input_is_http
    if input_is_http:
        cmd.extend(['-user_agent', self.headers['User-Agent']])

    if input_is_http and type(self.cookies) is requests.cookies.RequestsCookieJar:
        cookies_text = ''
        for cookie in self.cookies:
            cookies_text += cookie.name + "=" + cookie.value + "; path=" + cookie.path + '; domain=' + cookie.domain + '\n'
        if len(cookies_text) > 10:
            cookies_text = cookies_text[:-1]
        cmd.extend([
            '-cookies', cookies_text
        ])

    if FFMPEG_READRATE:
        # A whole number, so that ffmpeg does not read "1.0" as a ratio.
        cmd.extend(['-readrate', f'{float(FFMPEG_READRATE):g}'])

    # These are options of the HLS demuxer. ffmpeg refuses to start when
    # they are given for an input that is not HLS (AmateurTV serves a
    # progressive fMP4), and then the recording dies with the message
    # "Option max_reload not found".
    if '.m3u8' in str(url).lower() or input_is_local:
        cmd.extend([
            '-max_reload', '20',
            '-seg_max_retry', '20',
            '-m3u8_hold_counters', '20',
        ])

    cmd.extend([
        '-protocol_whitelist', 'file,https,tcp,tls,crypto,data',
        '-rw_timeout', '15000000',
        '-i', url,
        '-c:a', 'copy',
        '-c:v', 'copy',
    ])

    suffix = ''
    if hasattr(self, 'filename_extra_suffix'):
        suffix = self.filename_extra_suffix

    output_path = None
    if SEGMENT_TIME is not None:
        username = filename.rsplit('-', maxsplit=2)[0]
        # ffmpeg names the segment files itself. Their total size is the
        # progress of the recording, so the watchdog below can see that the
        # recording is still going. The name of the folder can contain
        # characters that have a meaning in a glob (e.g. "name [site]"),
        # so the pattern is escaped.
        segment_glob = glob.escape(username) + '-*' + glob.escape(suffix) + '.' + CONTAINER
        cmd.extend([
            '-f', 'segment',
            '-reset_timestamps', '1',
            '-segment_time', str(SEGMENT_TIME),
            '-strftime', '1',
            f'{username}-%Y%m%d-%H%M%S{suffix}.{CONTAINER}'
        ])
    else:
        output_path = os.path.splitext(filename)[0] + suffix + '.' + CONTAINER
        segment_glob = None
        # A recording can be interrupted, so the file has to stay playable on
        # its own. A fragmented mp4 keeps the index in front of every
        # fragment, unlike a plain mp4 that is unplayable when ffmpeg is
        # killed before it writes the index.
        #
        # +empty_moov is deliberately not used: it makes ffmpeg switch off
        # the automatic bitstream filtering, and ADTS AAC streams (Cam4 and
        # other MPEG-TS HLS sources) cannot be muxed into mp4 then.
        if CONTAINER == 'mp4':
            cmd.extend(['-movflags', '+frag_keyframe'])
        cmd.extend([output_path])

    class _Stopper:
        def __init__(self):
            self.stop = False

        def pls_stop(self):
            self.stop = True

    stopping = _Stopper()
    error = False
    stalled = False

    # The size of the recording, used to notice that ffmpeg stopped making
    # progress. A stream that dies quietly (the session token of the
    # playlist expires and the server sends nothing) would otherwise keep
    # ffmpeg running for hours without writing a single byte.
    segment_baseline = {}

    def segment_files():
        """The segment files ffmpeg writes, with their size."""
        if not segment_glob:
            return []
        found = []
        for path in glob.glob(segment_glob):
            try:
                found.append((path, os.path.getsize(path)))
            except OSError:
                pass
        return found

    def output_size():
        """How much has been written so far."""
        if output_path is not None:
            try:
                return os.path.getsize(output_path)
            except OSError:
                return 0
        # With segments the progress is the total size of the files. Files
        # that existed before ffmpeg started count only their growth, so a
        # previous show cannot hide a recording that produces nothing.
        total = 0
        for path, size in segment_files():
            baseline = segment_baseline.get(path)
            total += size if baseline is None else max(0, size - baseline)
        return total

    def watch(process):
        """Stop the recording when nothing is written any more."""
        nonlocal stalled
        last_size = output_size()
        last_change = time.monotonic()
        # A stream that never starts gets a longer grace period, so a slow
        # connection is not killed during the start.
        startup_timeout = max(FFMPEG_STALL_TIMEOUT * 3, 120)
        while process.poll() is None:
            time.sleep(2)
            if process.poll() is not None:
                return
            size = output_size()
            if size != last_size:
                last_size = size
                last_change = time.monotonic()
                continue
            timeout = FFMPEG_STALL_TIMEOUT if last_size > 0 else startup_timeout
            if time.monotonic() - last_change >= timeout:
                stalled = True
                self.logger.error(
                    f'No output for {timeout}s, stopping the stalled recording')
                try:
                    process.communicate(b'q', timeout=10)
                except Exception:
                    pass
                return

    # Chaturbate (and other LL-HLS sites) put a short lived session token in
    # the chunklist URLs of the master playlist. The master playlist is written
    # to disk once, when the recording starts, so the token inside it goes
    # stale while ffmpeg is still recording. Once it expires every segment
    # request fails with HTTP 403, the recording stalls, and the audio and
    # video renditions drift apart because they fail independently.
    #
    # Refreshing the master playlist periodically keeps the token alive.
    refresher = getattr(self, 'playlist_refresher', None)
    if refresher is not None:
        def refresh_loop():
            while not stopping.stop:
                time.sleep(PLAYLIST_REFRESH_INTERVAL)
                if stopping.stop:
                    return
                try:
                    refresher()
                except Exception:
                    pass

        Thread(target=refresh_loop, daemon=True).start()

    # Some sites split the stream into renditions and ffmpeg reads their
    # chunklists from local files. A chunklist holds only a few seconds of
    # the stream, so it has to be fetched again and again while the
    # recording runs.
    rendition_refresher = getattr(self, 'rendition_refresher', None)
    if rendition_refresher is not None:
        def rendition_loop():
            while not stopping.stop:
                time.sleep(RENDITION_REFRESH_INTERVAL)
                if stopping.stop:
                    return
                try:
                    rendition_refresher()
                except Exception:
                    pass

        Thread(target=rendition_loop, daemon=True).start()

    def execute():
        nonlocal error
        pdeathsig = _prepare_pdeathsig()
        if segment_glob:
            # The files of an earlier show must not hide a recording that
            # produces nothing, so their size is remembered before ffmpeg
            # starts.
            segment_baseline.update(dict(segment_files()))
        try:
            stderr = open(filename + '.stderr.log', 'w+') if DEBUG else subprocess.DEVNULL
            startupinfo = None
            if sys.platform == "win32":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            # A proxied channel tunnels every request through its proxy. The
            # input is a local playlist file, so the proxy cannot be passed
            # as an option of the input: the hls demuxer opens the segment
            # URLs itself and reads the proxy from the environment.
            env = None
            if getattr(self, 'proxy', None):
                env = os.environ.copy()
                env['http_proxy'] = self.proxy
                env['https_proxy'] = self.proxy
                env['no_proxy'] = ''
                # The tunnelled connection rides the httpproxy protocol, which
                # has to be whitelisted for the proxied input.
                for index, arg in enumerate(cmd):
                    if arg == '-protocol_whitelist' and 'httpproxy' not in cmd[index + 1]:
                        cmd[index + 1] += ',httpproxy'
                        break
            process = subprocess.Popen(
                args=cmd, env=env, stdin=subprocess.PIPE, stderr=stderr,
                stdout=subprocess.DEVNULL, startupinfo=startupinfo,
                # Its own process group: the whole group can be killed at
                # once, and ffmpeg does not take the application down with it.
                start_new_session=True, preexec_fn=pdeathsig)
        except OSError as e:
            if e.errno == errno.ENOENT:
                self.logger.error('FFMpeg executable not found!')
                error = True
                return
            else:
                self.logger.error("Got OSError, errno: " + str(e.errno))
                error = True
                return

        if FFMPEG_STALL_TIMEOUT:
            Thread(target=watch, args=(process,), daemon=True).start()

        while process.poll() is None:
            if stopping.stop:
                try:
                    process.communicate(b'q')
                except Exception:
                    pass
                break
            try:
                process.wait(1)
            except subprocess.TimeoutExpired:
                pass

        if stalled:
            # The recording was stopped because it stopped making progress.
            error = True
            return

        # ffmpeg does not always honour the quit command, e.g. when it waits
        # for a segment that never comes. The process group is killed then,
        # so nothing keeps writing to the disk.
        if process.poll() is None:
            _kill_group(process)
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                pass

        if process.returncode and process.returncode != 0 and process.returncode != 255:
            self.logger.error('The process exited with an error. Return code: ' + str(process.returncode))
            error = True
            return

    thread = Thread(target=execute)
    thread.start()
    self.stopDownload = lambda: stopping.pls_stop()
    thread.join()
    self.stopDownload = None
    return not error

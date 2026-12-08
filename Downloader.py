import os
import sys
import streamonitor.config as config
from streamonitor.managers.bulk_status_manager import BulkStatusManager
from streamonitor.managers.httpmanager import HTTPManager
from streamonitor.managers.climanager import CLIManager
from streamonitor.managers.zmqmanager import ZMQManager
from streamonitor.managers.outofspace_detector import OOSDetector
from streamonitor.clean_exit import CleanExit
from streamonitor.orphan_cleanup import sweep_orphan_ffmpeg
from streamonitor import single_instance
from streamonitor.hot_reload import configure_reloader, start_reload_watcher
from streamonitor.updater import start_update_watcher
from parameters import WEBSERVER_PORT
import streamonitor.sites  # must have

        
def is_docker():
    path = '/proc/self/cgroup'
    return (
        os.path.exists('/.dockerenv') or
        os.path.isfile(path) and any('docker' in line for line in open(path))
    )


def main():
    # Two instances record the same channels and fill the disk twice as
    # fast. The second one stops right here.
    if not single_instance.acquire(str(WEBSERVER_PORT)):
        print('Another instance of StreaMonitor is already running on port '
              f'{WEBSERVER_PORT}.')
        sys.exit(1)

    # The recording processes of a previous run keep writing to the disk
    # after the application was killed. They are swept before the first
    # recording starts.
    try:
        sweep_orphan_ffmpeg()
    except Exception:
        pass

    if not OOSDetector.disk_space_good():
        print(OOSDetector.under_threshold_message)
        sys.exit(1)

    streamers = config.loadStreamers()

    # Changed site and downloader files are picked up by the watcher, so a
    # fix does not require a restart of the whole instance. The baseline is
    # taken here; the watcher only reacts to files changed after startup.
    configure_reloader(streamers)
    start_reload_watcher(streamers)
    # The update watcher checks GitHub for a new version and applies it
    # through the hot reload above.
    start_update_watcher(streamers)

    clean_exit = CleanExit(streamers)

    oos_detector = OOSDetector(streamers)
    oos_detector.start()

    bulk_status_manager = BulkStatusManager(streamers)
    bulk_status_manager.start()

    if not is_docker():
        console_manager = CLIManager(streamers)
        console_manager.start()

    zmq_manager = ZMQManager(streamers)
    zmq_manager.start()

    http_manager = HTTPManager(streamers)
    http_manager.start()


main()

# Every manager runs in a daemon thread, so as soon as main() returns the
# interpreter starts its shutdown phase. That phase disables
# concurrent.futures, and with it the media pipeline (thumbnails, previews),
# which then fails with "cannot schedule new futures after interpreter
# shutdown" for every finished recording. The main thread therefore waits
# here until the application is stopped.
streamonitor.clean_exit.SHUTDOWN_EVENT.wait()

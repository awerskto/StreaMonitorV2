import os.path
import shutil
from time import sleep
import streamonitor.log as log
from threading import Thread
from parameters import DOWNLOADS_DIR, MIN_FREE_DISK_PERCENT
from streamonitor.disk_budget import budget_exceeded, budget_used_percent, space_good


class OOSDetector(Thread):
    under_threshold_message = 'Free space is under threshold.'
    budget_message = 'The disk budget is used up.'

    def __init__(self, streamers):
        super().__init__()
        self.streamers = streamers
        self.daemon = True
        self.logger = log.Logger("out_of_space_detector")
        self.budget_warned = False

    @staticmethod
    def free_space():
        usage = OOSDetector.space_usage()
        free_percent = usage.free / usage.total * 100
        return free_percent

    @staticmethod
    def space_usage():
        if os.path.exists(DOWNLOADS_DIR):
            usage = shutil.disk_usage(DOWNLOADS_DIR)
        else:
            usage = shutil.disk_usage('.')
        return usage

    @staticmethod
    def disk_space_good():
        # The percentage of the volume and the absolute limit in gigabytes.
        return space_good()

    def run(self):
        while True:
            # The budget is the first limit to hit: it stops the recordings
            # while the disk still has room. The free space of the volume is
            # the last line of defence.
            over_budget = budget_exceeded()
            if over_budget and not self.budget_warned:
                self.budget_warned = True
                self.logger.warning(
                    f'{self.budget_message} ({budget_used_percent():.0f}% of the budget)')
            if not over_budget:
                self.budget_warned = False

            if not self.disk_space_good() or over_budget:
                # Stopping the recording frees the space that the running
                # download would go on using. Closing the whole application
                # would take the web interface down with it, so the user
                # could not even see what filled the disk.
                if not self.disk_space_good():
                    self.logger.warning(self.under_threshold_message)
                for streamer in list(self.streamers):
                    if streamer.recording:
                        self.logger.warning(
                            f"[{streamer.siteslug}] {streamer.username}: "
                            "recording stopped, not enough free space")
                        try:
                            streamer.stop(None, None, True)
                        except Exception as e:
                            self.logger.error(e)
            sleep(5)

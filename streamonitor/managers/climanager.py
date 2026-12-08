import sys
from streamonitor.manager import Manager
from streamonitor.clean_exit import CleanExit
import streamonitor.log as log

if sys.platform != "win32":
    import readline


class CLIManager(Manager):
    def __init__(self, streamers):
        super().__init__(streamers)
        self.logger = log.Logger("manager_cli")

    def run(self):
        while True:
            try:
                line = input("> ")
            except EOFError:
                # The standard input is closed: the application runs as a
                # service and nobody types commands. That is not a reason to
                # stop the recordings, so the console goes quiet and the
                # thread ends. The application keeps running.
                self.logger.info('The standard input is closed, the console is off.')
                return
            except KeyboardInterrupt:
                self.do_quit()
                return
            line = line.strip()
            if not line:
                # An empty line is not a command. A heartbeat that keeps the
                # pipe open writes such lines every few minutes.
                continue
            reply = self.execCmd(line)
            if line == "quit":
                return
            self.logger.info(reply)

    def do_quit(self, _=None, __=None, ___=None):
        CleanExit(self.streamers)()

import zmq
from streamonitor.manager import Manager
import streamonitor.log as log
from parameters import ZMQ_BIND, ZMQ_ENABLED, ZMQ_PORT


class ZMQManager(Manager):
    """The remote console.

    The commands are the same as the ones of the console on the terminal,
    but they arrive over the network. The socket listens on the loopback
    interface only: the commands change what is recorded, so anybody who
    can reach the port would control the application. The interface is
    configurable for the setups that really need it.
    """

    def __init__(self, streamers):
        super().__init__(streamers)
        self.logger = log.Logger("manager_zmq")

    def run(self):
        if not ZMQ_ENABLED:
            self.logger.info('The remote console is off.')
            return
        try:
            context = zmq.Context.instance()
            socket = context.socket(zmq.REP)
        except Exception as e:
            self.logger.warning(f'The remote console is off: {e}')
            return
        try:
            socket.bind(f'tcp://{ZMQ_BIND}:{ZMQ_PORT}')
        except zmq.ZMQError as e:
            # Another instance of the application has the port. The
            # application itself works without the remote console.
            self.logger.warning(
                f'The remote console is off: the port {ZMQ_PORT} is taken ({e}).')
            socket.close()
            return

        self.logger.info(f'The remote console listens on {ZMQ_BIND}:{ZMQ_PORT}.')
        try:
            while True:
                line = socket.recv_string()
                self.logger.info("[ZMQ] " + line)
                reply = self.execCmd(line)
                if type(reply) is str:
                    socket.send_string(reply)
                else:
                    socket.send_string('')
        except Exception as e:
            self.logger.warning(f'The remote console stopped: {e}')
        finally:
            socket.close()

"""The remote console: the socket and the port.

The commands of the remote console change what is recorded, so the socket
must not be reachable from the network by accident.
"""
import os
import sys

import pytest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)


def test_the_socket_listens_on_the_loopback_interface():
    """The default has to be the loopback interface."""
    from parameters import ZMQ_BIND

    assert ZMQ_BIND == '127.0.0.1', \
        'the remote console must not listen on every interface'


def test_the_remote_console_can_be_switched_off():
    from parameters import ZMQ_ENABLED

    assert isinstance(ZMQ_ENABLED, bool)


def test_the_port_is_configurable():
    from parameters import ZMQ_PORT

    assert isinstance(ZMQ_PORT, int)
    assert 1 <= ZMQ_PORT <= 65535


def test_the_manager_survives_a_taken_port():
    """Another instance of the application has the port.

    The remote console goes quiet, the application keeps recording.
    """
    import zmq

    from streamonitor.managers import zmqmanager

    # A socket that holds the port.
    blocker = zmq.Context.instance().socket(zmq.REP)
    blocker.bind('tcp://127.0.0.1:0')
    port = blocker.getsockopt(zmq.LAST_ENDPOINT).decode()
    number = int(port.rsplit(':', 1)[1])

    class FakeLogger:
        def info(self, message):
            pass

        def warning(self, message):
            pass

    manager = zmqmanager.ZMQManager.__new__(zmqmanager.ZMQManager)
    manager.logger = FakeLogger()
    manager.streamers = []

    import parameters
    original_port = parameters.ZMQ_PORT
    original_bind = parameters.ZMQ_BIND
    parameters.ZMQ_PORT = number
    parameters.ZMQ_BIND = '127.0.0.1'
    try:
        # The manager must not raise: a taken port is not a reason to stop
        # the application.
        manager.run()
    finally:
        parameters.ZMQ_PORT = original_port
        parameters.ZMQ_BIND = original_bind
        blocker.close()


def test_the_commands_are_the_ones_of_the_console():
    """The remote console runs the same commands as the console."""
    from streamonitor.manager import Manager

    commands = {name for name in dir(Manager) if name.startswith('do_')}
    assert 'do_add' in commands
    assert 'do_remove' in commands
    assert 'do_start' in commands
    assert 'do_stop' in commands
    assert 'do_status' in commands

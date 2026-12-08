"""The remote console.

The commands are the same as the ones of the console on the terminal:
add, remove, start, stop, status. They travel over ZeroMQ to the
application.

    python3 Controller.py add <username> <website>
    python3 Controller.py remove <username>
    python3 Controller.py <start|stop> <username>
    python3 Controller.py status

The address of the application defaults to the loopback interface, the
same as the one the application listens on. Use -h <host> for another
machine.
"""
import sys

import zmq

from parameters import ZMQ_BIND, ZMQ_PORT


def target(argv):
    """The address of the application and the command."""
    if argv and argv[0] == '-h':
        if len(argv) < 2:
            print('usage: Controller.py -h <host> <command>')
            sys.exit(1)
        return argv[1], ' '.join(argv[2:])
    if argv and argv[0].startswith('--host='):
        return argv[0].split('=', 1)[1], ' '.join(argv[1:])
    return ZMQ_BIND, ' '.join(argv)


def main():
    host, command = target(sys.argv[1:])
    if not command.strip():
        print('usage: Controller.py <command>')
        sys.exit(1)
    socket = zmq.Context.instance().socket(zmq.REQ)
    socket.connect(f'tcp://{host}:{ZMQ_PORT}')
    socket.send_string(command)
    print(socket.recv_string())


if __name__ == '__main__':
    main()

"""The application must not die when the standard input closes.

The console reads the commands from the standard input. When the input is
a pipe from a program that ends, the pipe closes and the console used to
quit the whole application — the recordings stopped with it. The
application runs as a service, so it has to survive.
"""
import os
import sys

import pytest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)


class FakeCleanExit:
    """Records the calls instead of stopping the application."""
    calls = 0

    def __init__(self, streamers=None):
        self.streamers = streamers

    def __call__(self, streamers=None):
        FakeCleanExit.calls += 1

    def clean_exit(self, *args, **kwargs):
        FakeCleanExit.calls += 1


class FakeLogger:
    def info(self, message):
        pass

    def error(self, message):
        pass


def make_manager():
    """A console manager without the thread machinery."""
    from streamonitor.managers import climanager

    manager = climanager.CLIManager.__new__(climanager.CLIManager)
    manager.logger = FakeLogger()
    manager.streamers = []
    return manager


def test_the_console_does_not_quit_when_the_input_ends(monkeypatch):
    import builtins

    from streamonitor.managers import climanager

    monkeypatch.setattr(climanager, 'CleanExit', FakeCleanExit)
    FakeCleanExit.calls = 0

    def closed_input(prompt=''):
        raise EOFError

    monkeypatch.setattr(builtins, 'input', closed_input)

    make_manager().run()

    assert FakeCleanExit.calls == 0, 'the application was stopped'


def test_the_console_still_quits_on_the_quit_command(monkeypatch):
    import builtins

    from streamonitor.managers import climanager

    monkeypatch.setattr(climanager, 'CleanExit', FakeCleanExit)
    FakeCleanExit.calls = 0

    lines = iter(['quit'])
    monkeypatch.setattr(builtins, 'input', lambda prompt='': next(lines))

    make_manager().run()

    assert FakeCleanExit.calls == 1, 'the quit command must stop the application'


def test_the_console_stops_the_application_on_an_interrupt(monkeypatch):
    import builtins

    from streamonitor.managers import climanager

    monkeypatch.setattr(climanager, 'CleanExit', FakeCleanExit)
    FakeCleanExit.calls = 0

    def interrupted(prompt=''):
        raise KeyboardInterrupt

    monkeypatch.setattr(builtins, 'input', interrupted)

    make_manager().run()

    assert FakeCleanExit.calls == 1, 'the application must stop on an interrupt'

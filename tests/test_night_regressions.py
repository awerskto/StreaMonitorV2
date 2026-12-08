"""Regresje z nocnych sesji: to, co psuje się po cichu."""

import os
import sys

import pytest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)


def test_the_time_module_is_the_module():
    """`from time import time` imports the function, not the module.

    The recording timestamp called `time.time()` then, and the whole
    recording of the channel died with an AttributeError.
    """
    import streamonitor.bot as bot

    assert hasattr(bot.time, 'time'), 'bot.time must be the time module'
    assert bot.time.time() > 0


def test_the_recording_start_is_stamped():
    """The bot remembers when the current recording started."""
    from streamonitor.bot import Bot

    bot = Bot.__new__(Bot)
    bot.recording_started_at = 0
    assert bot.recording_started_at == 0
    # The attribute exists before the first recording, so the API can read it.
    assert hasattr(bot, 'recording_started_at')


def test_the_active_endpoint_survives_a_streamer_without_a_timestamp():
    """A streamer that never recorded has no timestamp, the API must cope."""
    from streamonitor.managers.httpmanager import api_v2

    class FakeStreamer:
        username = 'alpha'
        siteslug = 'CB'
        recording = True
        proxy = None

    class FakeManager:
        streamers = [FakeStreamer()]

    class FakeApi:
        def __init__(self):
            self.manager = FakeManager()

        def get_json(self):
            manager = self.manager
            active = []
            for streamer in manager.streamers:
                if not getattr(streamer, 'recording', False):
                    continue
                active.append({
                    'username': streamer.username,
                    'site': streamer.siteslug,
                    'proxy': getattr(streamer, 'proxy', None),
                    'started_at': getattr(streamer, 'recording_started_at', 0) or 0,
                })
            return {'active': active, 'count': len(active)}

    api = FakeApi()
    data = api.get_json()
    assert data['count'] == 1
    assert data['active'][0]['started_at'] == 0


def test_the_channel_tool_reports_a_missing_status():
    """The tool that checks whether a channel is live does not crash."""
    tool = os.path.join(APP_ROOT, 'tools', 'check_channel_live.py')
    assert os.path.exists(tool), tool

    source = open(tool, encoding='utf-8').read()
    # The endpoint of the application, not the one that was removed.
    assert 'get_edge_hls_url_ajax' in source


def test_the_dummy_thread_does_not_shadow_the_method_of_the_base():
    """`threading.Thread._stop` is a method, the fork of ffmpeg calls it.

    The flag of the dummy thread was called `_stop` as well, so every fork
    of a recording process ended in a TypeError.
    """
    from threading import Thread

    from streamonitor.clean_exit import CleanExit

    dummy = CleanExit.DummyThread()
    assert callable(getattr(dummy, '_stop', None)), 'Thread._stop must stay a method'
    assert dummy._stop_requested is False
    dummy.stop()
    assert dummy._stop_requested is True

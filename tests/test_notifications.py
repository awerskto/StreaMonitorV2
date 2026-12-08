"""Powiadomienia: poziomy, deduplikacja i brak powtórzeń."""
import os
import sys

import pytest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)

from streamonitor import notifications  # noqa: E402
from streamonitor.managers.httpmanager import db  # noqa: E402


# --- the levels ------------------------------------------------------------

def test_the_default_level_is_all(client):
    assert notifications.level_for('alpha', 'CB') == 'all'


def test_a_channel_without_a_subscription_gets_everything(client):
    notifications.notify('live', 'alpha is live', username='alpha', site='CB')
    assert len(db.list_notifications()) == 1


def test_the_level_none_silences_the_channel(client):
    notifications.set_level('alpha', 'CB', 'none')
    notifications.notify('live', 'alpha is live', username='alpha', site='CB')
    assert db.list_notifications() == []


def test_the_level_live_keeps_only_the_live_event(client):
    notifications.set_level('alpha', 'CB', 'live')
    notifications.notify('live', 'alpha is live', username='alpha', site='CB')
    notifications.notify('recording_ended', 'alpha ended', username='alpha', site='CB')
    assert [row['kind'] for row in db.list_notifications()] == ['live']


# --- the duplicates --------------------------------------------------------

def test_a_recording_is_announced_only_once(client):
    """The pipeline runs over a recording more than once.

    The sweep rebuilds the artifacts of a file whose poster failed and the
    backfill picks up the recordings of an earlier installation. The bell
    must not show the same recording every fifteen minutes.
    """
    path = 'alpha [CB]/alpha-20260101-120000.mp4'
    first = notifications.notify_recording_ready('alpha', 'CB', path=path)
    assert first is not None
    assert first is not False

    for _ in range(5):
        again = notifications.notify_recording_ready('alpha', 'CB', path=path)
        assert again is False, 'the recording was announced again'

    rows = db.list_notifications()
    assert len(rows) == 1
    assert rows[0]['kind'] == 'recording_ready'


def test_two_recordings_are_announced_separately(client):
    first = 'alpha [CB]/alpha-20260101-120000.mp4'
    second = 'alpha [CB]/alpha-20260101-130000.mp4'
    assert notifications.notify_recording_ready('alpha', 'CB', path=first)
    assert notifications.notify_recording_ready('alpha', 'CB', path=second)
    assert len(db.list_notifications()) == 2


def test_the_level_of_the_channel_still_applies_to_the_ready_event(client):
    notifications.set_level('alpha', 'CB', 'none')
    result = notifications.notify_recording_ready('alpha', 'CB',
                                                 path='alpha [CB]/a.mp4')
    assert not result
    assert db.list_notifications() == []


def test_the_live_event_is_announced_every_time(client):
    """The channel can go live again, so the event repeats."""
    first = notifications.notify('live', 'alpha is live', username='alpha', site='CB')
    second = notifications.notify('live', 'alpha is live', username='alpha', site='CB')
    assert first and second
    assert len(db.list_notifications()) == 2


# --- updates ---------------------------------------------------------------

def test_update_available_is_announced_once_per_revision(client):
    sha = 'a' * 40
    assert notifications.notify_update(
        sha, repo='awerskto/StreaMonitorV2', branch='main') is not False
    assert notifications.notify_update(
        sha, repo='awerskto/StreaMonitorV2', branch='main') is False

    rows = db.list_notifications()
    assert len(rows) == 1
    assert rows[0]['kind'] == 'update'
    assert rows[0]['username'] is None
    assert rows[0]['site'] is None
    assert rows[0]['title'] == 'Update available: aaaaaaaaaa'
    assert 'awerskto/StreaMonitorV2@main' in rows[0]['body']


def test_update_installed_and_available_are_separate_events(client):
    sha = 'b' * 40
    assert notifications.notify_update(
        sha, repo='awerskto/StreaMonitorV2', branch='main',
        status='installed',
        changed=['streamonitor/sites/myfreecams.py'],
        restart_required=['Downloader.py'])
    assert notifications.notify_update(
        sha, repo='awerskto/StreaMonitorV2', branch='main',
        status='installed') is False

    rows = db.list_notifications()
    assert len(rows) == 1
    assert rows[0]['title'] == 'Update installed: bbbbbbbbbb'
    assert '1 file(s) updated' in rows[0]['body']
    assert 'Restart required: Downloader.py' in rows[0]['body']

    assert notifications.notify_update(
        sha, repo='awerskto/StreaMonitorV2', branch='main')
    assert len(db.list_notifications()) == 2


def test_update_without_a_sha_is_not_announced(client):
    assert notifications.notify_update('') is False
    assert db.list_notifications() == []


# --- the hook --------------------------------------------------------------

def test_the_hook_does_not_announce_a_recording_twice(client):
    """The hook of the media pipeline is the one that sends the event."""
    from streamonitor.managers.httpmanager import media_hooks

    class FakeJob:
        username = 'alpha'
        site = 'CB'
        rel_path = 'alpha [CB]/alpha-20260101-120000.mp4'
        abs_path = '/tmp/does-not-exist.mp4'
        log = None

    job = FakeJob()
    assert media_hooks.hook_notification(job) is True
    assert media_hooks.hook_notification(job) is False
    assert len(db.list_notifications()) == 1

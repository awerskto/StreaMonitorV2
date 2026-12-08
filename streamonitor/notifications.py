"""Notifications about the channels the user follows.

The levels work like the subscription bell of a video platform:

* ``all``     - every event of the channel: it went live, the recording
  ended, the recording is ready,
* ``live``    - only the moment that matters: the channel went live,
* ``none``    - nothing at all.

A channel without a subscription gets the events of the ``all`` level, so
the notifications work right after a channel is added. The notifications
themselves live in the database, so they survive a restart of the
application.
"""

import os
import threading

from streamonitor.managers.httpmanager import db

# The levels of a subscription, from the most to the least talkative.
LEVELS = ('all', 'live', 'none')

# The level of a channel that was never subscribed to.
DEFAULT_LEVEL = 'all'

# The events of a channel, and the lowest level that still shows them.
# A lower level in the list means a louder event.
EVENTS = {
    'live': 'live',
    'recording_ready': 'live',
    'recording_ended': 'all',
    'error': 'all',
    'update': 'all',
}

_lock = threading.Lock()


def level_for(username, site):
    """The notification level of a channel."""
    if not username:
        return DEFAULT_LEVEL
    try:
        row = db.get_subscription(username, site)
    except Exception:
        return DEFAULT_LEVEL
    if row is None:
        return DEFAULT_LEVEL
    level = row['level']
    return level if level in LEVELS else DEFAULT_LEVEL


def set_level(username, site, level):
    """Set the notification level of a channel."""
    if level not in LEVELS:
        raise ValueError(f'unknown level: {level}')
    db.set_subscription(username, site, level)


def _wanted(username, site, kind):
    """True when an event is worth a notification for this channel."""
    level = level_for(username, site)
    if level == 'none':
        return False
    needed = EVENTS.get(kind, 'all')
    # The levels are ordered, so the index decides.
    return LEVELS.index(level) <= LEVELS.index(needed)


def notify(kind, title, username=None, site=None, body=None, path=None):
    """Store a notification, when the channel is subscribed to it."""
    try:
        if not _wanted(username, site, kind):
            return None
        with _lock:
            notification_id = db.add_notification(
                kind, title, username=username, site=site, body=body, path=path)
            db.prune_notifications()
        return notification_id
    except Exception:
        # A notification must never break the recording.
        return None


def notify_live(streamer):
    """The channel went live."""
    return notify(
        'live',
        f'{streamer.username} is live',
        username=streamer.username,
        site=streamer.siteslug,
    )


def notify_recording_ended(streamer, path=None):
    """The recording of the channel ended."""
    return notify(
        'recording_ended',
        f'{streamer.username} finished recording',
        username=streamer.username,
        site=streamer.siteslug,
        path=path,
    )


def notify_recording_ready(username, site, path=None):
    """The recording is processed and can be watched.

    The pipeline runs over a recording more than once (a rebuild of the
    artifacts, the backfill of an earlier installation), so the event is
    sent once per recording: without the check the bell would show the
    same recording over and over.
    """
    if path and _already_notified(path):
        return False
    return notify(
        'recording_ready',
        f'{username} · the recording is ready',
        username=username,
        site=site,
        path=path,
    )


def _already_notified(path):
    """True when the recording was already announced."""
    try:
        row = db.query_one(
            "SELECT id FROM notifications WHERE kind = 'recording_ready' AND path = ?",
            (path,))
    except Exception:
        return False
    return row is not None


def notify_update(sha, repo='', branch='', status='available',
                  changed=None, restart_required=None):
    """Announce an available or an installed update of the application.

    The notification is global (it does not belong to a channel), and is
    sent once per revision and status, so the periodic check does not fill
    the bell with the same commit over and over.
    """
    if not sha:
        return False
    key = f'{status}:{repo}@{branch}:{sha}'
    try:
        row = db.query_one(
            "SELECT id FROM notifications WHERE kind = 'update' AND path = ?",
            (key,))
    except Exception:
        row = None
    if row is not None:
        return False

    short = sha[:10]
    if status == 'installed':
        title = f'Update installed: {short}'
        details = []
        if changed:
            details.append(f'{len(changed)} file(s) updated')
        if restart_required:
            details.append('Restart required: ' + ', '.join(restart_required))
        body = '. '.join(details) or None
    else:
        title = f'Update available: {short}'
        source = f'{repo}@{branch}' if repo and branch else (repo or branch)
        body = f'{source} - run update to install it' if source else None
    result = notify('update', title, body=body, path=key)
    return result if result is not None else False

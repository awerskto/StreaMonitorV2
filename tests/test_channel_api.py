"""Tests of the channel preview: its state, the recording and the folder."""
import os
import shutil
import time

import pytest

from streamonitor.managers.httpmanager import db


def make_folder(downloads, username, site, files=('a.mp4', 'b.mp4')):
    folder = os.path.join(downloads, f'{username} [{site}]')
    os.makedirs(folder, exist_ok=True)
    paths = []
    for index, name in enumerate(files):
        path = os.path.join(folder, name)
        with open(path, 'wb') as handle:
            handle.write(b'x' * (1024 * (index + 1)))
        paths.append(os.path.relpath(path, downloads))
    return folder, paths


def register(downloads, username, site, files):
    for index, rel in enumerate(files):
        abs_path = os.path.join(downloads, rel)
        stat = os.stat(abs_path)
        db.upsert_media(rel, username, site, stat.st_size, stat.st_mtime,
                        duration=10.0 + index, width=320, height=240)


# --- the state of a channel ------------------------------------------------

def test_channel_reports_the_folder(client, workdir):
    downloads = os.path.join(workdir, 'downloads')
    _, files = make_folder(downloads, 'alpha', 'CB')
    register(downloads, 'alpha', 'CB', files)

    response = client.get('/api/v2/channels/alpha/CB')
    assert response.status_code == 200
    data = response.get_json()
    assert data['username'] == 'alpha'
    assert data['count'] == 2
    assert data['total_size'] > 0
    # The channel is not monitored in the test.
    assert data['monitored'] is False
    assert data['running'] is False


def test_channel_reports_the_recording_in_progress(client, workdir):
    downloads = os.path.join(workdir, 'downloads')
    folder, files = make_folder(downloads, 'alpha', 'CB', files=('a.mp4',))
    register(downloads, 'alpha', 'CB', files)
    # A file that the pipeline does not know yet is being written.
    fresh = os.path.join(folder, 'live.mp4')
    with open(fresh, 'wb') as handle:
        handle.write(b'y' * 10)

    response = client.get('/api/v2/channels/alpha/CB')
    assert response.status_code == 200
    assert response.get_json()['in_progress'] == ['live.mp4']


# --- start and stop the recording -----------------------------------------

def test_start_the_recording_adds_the_channel(client, workdir):
    response = client.post('/api/v2/channels/alpha/CB/record',
                           json={'recording': True})
    assert response.status_code == 200
    data = response.get_json()
    assert data['monitored'] is True
    assert data['running'] is True


def test_stop_the_recording(client):
    client.post('/api/v2/channels/alpha/CB/record', json={'recording': True})
    response = client.post('/api/v2/channels/alpha/CB/record',
                           json={'recording': False})
    assert response.status_code == 200
    assert response.get_json()['running'] is False


def test_stopping_a_channel_that_does_not_exist_is_404(client):
    response = client.post('/api/v2/channels/ghost/CB/record',
                           json={'recording': False})
    assert response.status_code == 404


# --- clearing the folder ---------------------------------------------------

def test_clearing_the_folder_deletes_the_recordings(client, workdir):
    downloads = os.path.join(workdir, 'downloads')
    folder, files = make_folder(downloads, 'alpha', 'CB')
    register(downloads, 'alpha', 'CB', files)

    response = client.delete('/api/v2/channels/alpha/CB/folder')
    assert response.status_code == 200
    data = response.get_json()
    assert data['deleted'] == 2
    assert data['kept'] == []
    # The folder is gone with its helper files.
    assert not os.path.isdir(folder)
    # The database knows nothing about them any more.
    assert db.list_media('alpha', 'CB') == []


def test_clearing_the_folder_keeps_the_recording_in_progress(client, workdir):
    downloads = os.path.join(workdir, 'downloads')
    folder, files = make_folder(downloads, 'alpha', 'CB', files=('old.mp4',))
    register(downloads, 'alpha', 'CB', files)
    # The recording that is being written right now.
    fresh = os.path.join(folder, 'live.mp4')
    with open(fresh, 'wb') as handle:
        handle.write(b'y' * 10)

    response = client.delete('/api/v2/channels/alpha/CB/folder')
    assert response.status_code == 200
    data = response.get_json()
    assert data['deleted'] == 1
    assert data['kept'] == ['live.mp4']
    # The old recording is gone, the new one is still there.
    assert not os.path.exists(os.path.join(folder, 'old.mp4'))
    assert os.path.exists(fresh)


def test_clearing_a_folder_that_does_not_exist(client):
    response = client.delete('/api/v2/channels/ghost/CB/folder')
    assert response.status_code == 200
    assert response.get_json()['deleted'] == 0


def test_clearing_the_folder_needs_the_csrf_header(client, workdir):
    downloads = os.path.join(workdir, 'downloads')
    make_folder(downloads, 'alpha', 'CB')
    response = client.delete('/api/v2/channels/alpha/CB/folder',
                             headers={'X-Requested-With': 'evil'})
    assert response.status_code == 403


def test_clearing_the_folder_rejects_a_path_traversal(client):
    response = client.delete('/api/v2/channels/..%2F..%2Fetc/CB/folder')
    assert response.status_code in (400, 404)


# --- the profile ------------------------------------------------------------

def test_the_profile_can_be_deleted(client, workdir):
    downloads = os.path.join(workdir, 'downloads')
    folder, files = make_folder(downloads, 'alpha', 'CB')
    register(downloads, 'alpha', 'CB', files)
    client.post('/api/v2/channels/alpha/CB/record', json={'recording': True})

    response = client.delete('/api/v2/streamers/alpha/CB')
    assert response.status_code == 200
    # The recordings stay in the folder.
    assert os.path.isdir(folder)
    assert db.list_media('alpha', 'CB')

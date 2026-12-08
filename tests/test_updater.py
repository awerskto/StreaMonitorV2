"""Tests for the source updater (GitHub tarball -> files -> hot reload).

The network is replaced with a fake tarball and a fake commit lookup. The
files are written into a temporary project directory, so the repository and
the local configuration are never touched.
"""
import io
import json
import os
import sys
import tarfile

import pytest

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)

from streamonitor import updater  # noqa: E402


def make_tarball(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode()
            info = tarfile.TarInfo('StreaMonitorV2-abc1234/' + name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    buffer.seek(0)
    return buffer


def make_project(tmp_path):
    project = tmp_path / 'project'
    (project / 'streamonitor' / 'sites').mkdir(parents=True)
    (project / 'streamonitor' / 'sites' / 'old.py').write_text('old site')
    (project / 'Downloader.py').write_text('old downloader')
    (project / 'parameters.py').write_text("SEGMENT_TIME = '1:00:00'\n")
    (project / 'config.json').write_text('{"local": true}')
    (project / 'proxies.json').write_text('{"local": true}')
    (project / '.env').write_text('STRMNTR_PASSWORD=local')
    return project


def patch_remote(monkeypatch, archive, sha='a' * 40):
    calls = {'download': 0, 'notify': []}
    monkeypatch.setattr(
        updater, '_notify_update',
        lambda *args, **kwargs: calls['notify'].append((args, kwargs)))

    monkeypatch.setattr(updater, '_fetch_remote_sha',
                        lambda repo, branch, token='': sha)

    def fake_download(repo, ref, token=''):
        calls['download'] += 1
        archive.seek(0)
        return archive

    monkeypatch.setattr(updater, '_download_tarball', fake_download)

    reload_calls = []

    def fake_reload(streamers=None):
        reload_calls.append(streamers)
        return {
            'changed': ['streamonitor/sites/old.py'],
            'reloaded': ['streamonitor.sites.old'],
            'migrated': 1,
            'restart_required': ['Downloader.py'],
            'errors': [],
            'ok': True,
        }

    monkeypatch.setattr(updater.hot_reload, 'reload_now', fake_reload)
    return calls, reload_calls


# --- path filtering -------------------------------------------------------

def test_runtime_files_are_allowed():
    assert updater.is_allowed('Downloader.py')
    assert updater.is_allowed('Controller.py')
    assert updater.is_allowed('requirements.txt')
    assert updater.is_allowed('streamonitor/sites/myfreecams.py')
    assert updater.is_allowed('streamonitor/hot_reload.py')
    assert updater.is_allowed('streamonitor/managers/httpmanager/static/streamonitor@tube/tube.css')
    assert updater.is_allowed('streamonitor/managers/httpmanager/skins/tube/templates/index.html.jinja')


def test_configuration_and_non_runtime_files_are_refused():
    for path in ('config.json', 'proxies.json', 'parameters.py', '.env', '.env.local',
                 'stripchat_mouflon_keys.json', 'streamonitor/sites/x/__pycache__/a.pyc',
                 'streamonitor/downloads/x.py', 'downloads/file.py', '.cache/x.py',
                 'tests/test_x.py', 'README.md', 'Dockerfile', 'docs/x.png',
                 'streamonitor/foo.pyc', '../outside.py', '/etc/passwd', ''):
        assert not updater.is_allowed(path), path


def test_protected_detection():
    assert updater.is_protected('config.json')
    assert updater.is_protected('proxies.json')
    assert updater.is_protected('parameters.py')
    assert updater.is_protected('.env')
    assert updater.is_protected('.env.example')
    assert updater.is_protected('stripchat_mouflon_keys.json')
    assert updater.is_protected('streamonitor/sites/stripchat_mouflon_keys.json')
    assert updater.is_protected('downloads/Foo [CB]/a.mp4')
    assert not updater.is_protected('streamonitor/sites/myfreecams.py')


# --- applying an update ---------------------------------------------------

def test_apply_update_writes_runtime_files_and_protects_configs(tmp_path, monkeypatch):
    project = make_project(tmp_path)
    archive = make_tarball({
        'Downloader.py': 'new downloader',
        'parameters.py': 'PARAM = 1\n',
        'streamonitor/sites/old.py': 'new site',
        'streamonitor/sites/new_site.py': 'brand new site',
        'streamonitor/managers/httpmanager/static/streamonitor@tube/tube.css': 'body{}',
        'config.json': 'EVIL CONFIG',
        'proxies.json': 'EVIL PROXIES',
        '.env': 'EVIL=1',
        'stripchat_mouflon_keys.json': 'EVIL KEYS',
        'tests/test_old.py': 'ignored',
        'README.md': 'ignored',
        '../outside.txt': 'escape',
    })
    calls, reload_calls = patch_remote(monkeypatch, archive)
    state_path = tmp_path / 'cache' / 'updater_state.json'
    streamers = [object()]

    result = updater.apply_update(streamers, root=project, state_path=state_path)

    assert result['ok'] is True, result
    assert result['up_to_date'] is False
    assert result['remote_sha'] == 'a' * 40
    assert set(result['changed_files']) == {
        'Downloader.py',
        'streamonitor/sites/old.py',
        'streamonitor/sites/new_site.py',
        'streamonitor/managers/httpmanager/static/streamonitor@tube/tube.css',
    }
    assert (project / 'streamonitor/sites/old.py').read_text() == 'new site'
    assert (project / 'streamonitor/sites/new_site.py').read_text() == 'brand new site'
    assert (project / 'Downloader.py').read_text() == 'new downloader'
    assert (project / 'streamonitor/managers/httpmanager/static/streamonitor@tube/tube.css').read_text() == 'body{}'

    # Local configuration and secrets are untouched, and the malicious
    # copies in the archive are reported but not written. parameters.py is
    # local configuration too (SEGMENT_TIME): the user's value survives.
    assert (project / 'parameters.py').read_text() == "SEGMENT_TIME = '1:00:00'\n"
    assert (project / 'config.json').read_text() == '{"local": true}'
    assert (project / 'proxies.json').read_text() == '{"local": true}'
    assert (project / '.env').read_text() == 'STRMNTR_PASSWORD=local'
    assert not (project / 'stripchat_mouflon_keys.json').exists()
    assert set(result['protected_skipped']) == {
        'config.json', 'proxies.json', 'parameters.py', '.env',
        'stripchat_mouflon_keys.json'}
    assert not (project / 'tests/test_old.py').exists()
    assert not (project / 'README.md').exists()
    assert not (tmp_path / 'outside.txt').exists()

    assert reload_calls == [streamers]
    assert result['reloaded'] == ['streamonitor.sites.old']
    assert result['migrated'] == 1
    assert result['restart_required'] == ['Downloader.py']

    state = json.loads(state_path.read_text())
    assert state['applied_sha'] == 'a' * 40
    assert state['applied_repo'] == 'awerskto/StreaMonitorV2'
    assert state['applied_branch'] == 'main'
    assert 'token' not in state

    # The bell gets one notification about the installed revision.
    assert len(calls['notify']) == 1
    args, kwargs = calls['notify'][0]
    assert args == ('a' * 40, 'awerskto/StreaMonitorV2', 'main', 'installed')
    assert kwargs['restart_required'] == ['Downloader.py']
    assert kwargs['changed']

    # The same commit is not downloaded again.
    again = updater.apply_update(streamers, root=project, state_path=state_path)
    assert again['ok'] is True
    assert again['up_to_date'] is True
    assert again['changed_files'] == []
    assert calls['download'] == 1
    assert len(reload_calls) == 1

    # force downloads again, but unchanged files are still not rewritten.
    forced = updater.apply_update(streamers, root=project,
                                  state_path=state_path, force=True)
    assert forced['ok'] is True
    assert forced['changed_files'] == []
    assert forced['unchanged_files'] >= 4
    assert calls['download'] == 2


def test_requirements_change_warns_and_requires_restart(tmp_path, monkeypatch):
    project = make_project(tmp_path)
    archive = make_tarball({
        'Downloader.py': 'old downloader',
        'requirements.txt': 'requests==2.32.0\n',
    })
    patch_remote(monkeypatch, archive)
    state_path = tmp_path / 'cache' / 'updater_state.json'

    result = updater.apply_update([], root=project, state_path=state_path)

    assert result['ok'] is True, result
    assert result['requirements_changed'] is True
    assert 'requirements.txt' in result['restart_required']
    assert any('pip install' in warning for warning in result['warnings'])
    assert (project / 'requirements.txt').read_text() == 'requests==2.32.0\n'


def test_download_error_is_reported_and_not_applied(tmp_path, monkeypatch):
    project = make_project(tmp_path)
    state_path = tmp_path / 'cache' / 'updater_state.json'
    monkeypatch.setattr(updater, '_fetch_remote_sha',
                        lambda repo, branch, token='': 'b' * 40)

    def broken(repo, ref, token=''):
        raise RuntimeError('GitHub is down')

    monkeypatch.setattr(updater, '_download_tarball', broken)
    result = updater.apply_update([], root=project, state_path=state_path)

    assert result['ok'] is False
    assert any('GitHub is down' in error for error in result['errors'])
    assert (project / 'Downloader.py').read_text() == 'old downloader'
    state = json.loads(state_path.read_text())
    assert 'applied_sha' not in state
    assert 'GitHub is down' in state['last_error']


def test_reload_error_keeps_update_unapplied(tmp_path, monkeypatch):
    project = make_project(tmp_path)
    archive = make_tarball({'Downloader.py': 'new downloader'})
    patch_remote(monkeypatch, archive)
    monkeypatch.setattr(updater.hot_reload, 'reload_now', lambda streamers=None: {
        'changed': ['Downloader.py'],
        'reloaded': [],
        'migrated': 0,
        'restart_required': [],
        'errors': ['Downloader.py: SyntaxError: bad'],
        'ok': False,
    })
    state_path = tmp_path / 'cache' / 'updater_state.json'
    result = updater.apply_update([], root=project, state_path=state_path)
    assert result['ok'] is False
    assert any('SyntaxError' in error for error in result['errors'])
    state = json.loads(state_path.read_text())
    assert 'applied_sha' not in state


def test_check_update_compares_state(tmp_path, monkeypatch):
    state_path = tmp_path / 'cache' / 'updater_state.json'
    notices = []
    monkeypatch.setattr(updater, '_default_state_path', lambda: str(state_path))
    monkeypatch.setattr(updater, '_fetch_remote_sha',
                        lambda repo, branch, token='': 'c' * 40)
    monkeypatch.setattr(updater, '_notify_update',
                        lambda *args, **kwargs: notices.append((args, kwargs)))

    first = updater.check_update()
    assert first['ok'] is True
    assert first['up_to_date'] is False
    assert first['remote_sha'] == 'c' * 40
    assert notices == [(('c' * 40, 'awerskto/StreaMonitorV2', 'main',
                          'available'), {})]

    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({
        'applied_sha': 'c' * 40,
        'applied_repo': 'awerskto/StreaMonitorV2',
        'applied_branch': 'main',
    }))
    second = updater.check_update()
    assert second['ok'] is True
    assert second['up_to_date'] is True
    assert len(notices) == 1


def test_status_hides_token(tmp_path, monkeypatch):
    state_path = tmp_path / 'updater_state.json'
    monkeypatch.setattr(updater, '_default_state_path', lambda: str(state_path))
    monkeypatch.setattr(parameters_module(), 'UPDATE_TOKEN', 'secret-token')
    status = updater.status()
    assert 'token' not in status
    assert 'secret-token' not in json.dumps(status)
    assert status['repo'] == 'awerskto/StreaMonitorV2'


def parameters_module():
    import parameters
    return parameters


# --- HTTP API and console -----------------------------------------------

def test_update_endpoint_requires_csrf_header(client):
    response = client.post('/api/v2/update', headers={'X-Requested-With': ''})
    assert response.status_code == 403


def test_update_endpoint_applies_update(client, monkeypatch):
    from streamonitor import updater as updater_module
    calls = []

    def fake_apply(streamers=None, force=False):
        calls.append((streamers, force))
        return {
            'ok': True, 'up_to_date': False, 'repo': 'awerskto/StreaMonitorV2',
            'branch': 'main', 'remote_sha': 'd' * 40, 'applied_sha': 'd' * 40,
            'changed_files': ['streamonitor/sites/myfreecams.py'],
            'unchanged_files': 0, 'protected_skipped': [], 'ignored_files': [],
            'reloaded': ['streamonitor.sites.myfreecams'], 'migrated': 1,
            'restart_required': [], 'requirements_changed': False,
            'warnings': [], 'errors': [],
        }

    monkeypatch.setattr(updater_module, 'apply_update', fake_apply)
    response = client.post('/api/v2/update')
    assert response.status_code == 200
    data = response.get_json()
    assert data['reloaded'] == ['streamonitor.sites.myfreecams']
    assert data['ok'] is True
    assert len(calls) == 1
    assert calls[0][0] is client.manager.streamers
    assert calls[0][1] is False


def test_update_endpoint_force_and_errors(client, monkeypatch):
    from streamonitor import updater as updater_module
    calls = []

    def fake_apply(streamers=None, force=False):
        calls.append(force)
        return {
            'ok': False, 'up_to_date': False, 'changed_files': [],
            'reloaded': [], 'migrated': 0, 'restart_required': [],
            'warnings': [], 'errors': ['download: nope'],
        }

    monkeypatch.setattr(updater_module, 'apply_update', fake_apply)
    response = client.post('/api/v2/update', json={'force': True})
    assert response.status_code == 207
    assert response.get_json()['errors'] == ['download: nope']
    assert calls == [True]


def test_update_endpoint_check_only(client, monkeypatch):
    from streamonitor import updater as updater_module
    called = []

    def fake_check():
        called.append(True)
        return {'ok': True, 'up_to_date': True, 'remote_sha': 'e' * 40,
                'applied_sha': 'e' * 40, 'errors': []}

    def forbidden_apply(*args, **kwargs):
        raise AssertionError('apply_update must not be called for check_only')

    monkeypatch.setattr(updater_module, 'check_update', fake_check)
    monkeypatch.setattr(updater_module, 'apply_update', forbidden_apply)
    response = client.post('/api/v2/update', json={'check_only': True})
    assert response.status_code == 200
    data = response.get_json()
    assert data['up_to_date'] is True
    assert called == [True]


def test_update_status_endpoint(client, monkeypatch):
    from streamonitor import updater as updater_module
    monkeypatch.setattr(updater_module, 'status', lambda: {
        'enabled': True, 'interval': 21600, 'repo': 'awerskto/StreaMonitorV2',
        'branch': 'main', 'applied_sha': 'f' * 40, 'up_to_date': True,
    })
    response = client.get('/api/v2/update')
    assert response.status_code == 200
    data = response.get_json()
    assert data['branch'] == 'main'
    assert data['up_to_date'] is True


def test_console_update_command(monkeypatch):
    from streamonitor import updater as updater_module
    from streamonitor.manager import Manager

    monkeypatch.setattr(updater_module, 'apply_update', lambda streamers=None, **kw: {
        'ok': True, 'up_to_date': False, 'repo': 'awerskto/StreaMonitorV2',
        'branch': 'main', 'remote_sha': '1' * 40, 'applied_sha': '1' * 40,
        'changed_files': ['streamonitor/sites/myfreecams.py'],
        'unchanged_files': 0, 'protected_skipped': [], 'ignored_files': [],
        'reloaded': ['streamonitor.sites.myfreecams'], 'migrated': 1,
        'restart_required': [], 'requirements_changed': False,
        'warnings': [], 'errors': [],
    })
    manager = Manager([])
    reply = manager.execCmd('update')
    assert 'Updated to' in reply
    assert 'Reloaded: streamonitor.sites.myfreecams' in reply
    assert '1 streamer(s) moved' in reply

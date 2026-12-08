"""Tests for the in-process hot reload.

The integration tests run in a subprocess on a temporary copy of the
project. Reloading modules mutates sys.modules and replaces the site
classes, so it must not touch the interpreter that runs the other tests.
"""
import os
import subprocess
import sys

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)

from streamonitor import hot_reload  # noqa: E402


# --- classification ------------------------------------------------------

def test_reloadable_files_are_the_sites_downloaders_and_core():
    assert hot_reload.is_reloadable('parameters.py')
    assert hot_reload.is_reloadable('streamonitor/bot.py')
    assert hot_reload.is_reloadable('streamonitor/disk_budget.py')
    assert hot_reload.is_reloadable('streamonitor/sites/myfreecams.py')
    assert hot_reload.is_reloadable('streamonitor/downloaders/ffmpeg.py')
    assert hot_reload.is_reloadable('streamonitor/utils/proxy_config.py')


def test_managers_and_package_inits_require_a_restart():
    assert not hot_reload.is_reloadable('streamonitor/manager.py')
    assert not hot_reload.is_reloadable('streamonitor/managers/httpmanager/api_v2.py')
    assert not hot_reload.is_reloadable('streamonitor/managers/httpmanager/httpmanager.py')
    assert not hot_reload.is_reloadable('streamonitor/hot_reload.py')
    assert not hot_reload.is_reloadable('streamonitor/sites/__init__.py')
    assert not hot_reload.is_reloadable('README.md')


def test_module_name():
    assert hot_reload.module_name('parameters.py') == 'parameters'
    assert hot_reload.module_name('streamonitor/sites/myfreecams.py') == \
        'streamonitor.sites.myfreecams'
    assert hot_reload.module_name('README.md') is None


# --- end to end on a temporary copy -------------------------------------

_TEMP_SITE = '''from streamonitor.bot import Bot


class HotTestSite(Bot):
    site = 'HotTestSite'
    siteslug = 'HTS'
    aliases = ()

    def getWebsiteURL(self):
        return 'https://example.invalid/'

    def version(self):
        return 100
'''

_SCRIPT = r'''
import importlib
import os
import sys

root = os.getcwd()
sys.path.insert(0, root)

import streamonitor.sites  # noqa: F401
import parameters
from streamonitor.bot import Bot, LOADED_SITES
from streamonitor.hot_reload import HotReloader

from streamonitor.sites.hot_test_site import HotTestSite

import streamonitor.downloaders.ffmpeg as ff

inst = HotTestSite.__new__(HotTestSite)
inst.username = 'tester'
inst.getVideo = ff.getVideoFfmpeg
original_set = LOADED_SITES
old_cls = HotTestSite
assert old_cls in original_set

reloader = HotReloader(root=root)
reloader.configure([inst])

site_path = os.path.join(root, 'streamonitor', 'sites', 'hot_test_site.py')

# 1. Change a site file. The first scan only arms the reload; the second
# identical scan applies it.
with open(site_path, 'r') as handle:
    source = handle.read()
assert 'return 100' in source
with open(site_path, 'w') as handle:
    handle.write(source.replace('return 100', 'return 200'))

first_scan = reloader.scan()
result, pending = reloader.reload_after_stable(None, first_scan)
assert result is None and pending is not None
assert inst.__class__ is old_cls

second_scan = reloader.scan()
result, pending = reloader.reload_after_stable(pending, second_scan)
assert result is not None and result['ok'], result
assert result['migrated'] == 1, result
new_cls = inst.__class__
assert new_cls is not old_cls
assert inst.version() == 200
assert sys.modules['streamonitor.bot'].LOADED_SITES is original_set
assert LOADED_SITES is original_set
assert new_cls in original_set
assert old_cls not in original_set
assert Bot.str2site('HotTestSite') is new_cls
same_module = [c for c in original_set
               if getattr(c, '__module__', None) == 'streamonitor.sites.hot_test_site']
assert same_module == [new_cls], same_module

# The managers and the API imported LOADED_SITES by value; they must see
# the same set object.
import streamonitor.managers.httpmanager.api_v2 as api_v2
import streamonitor.managers.bulk_status_manager as bulk
assert api_v2.LOADED_SITES is original_set
assert bulk.LOADED_SITES is original_set

# 2. A syntax error is reported, the old class keeps working and the
# fixed file is applied afterwards.
with open(site_path, 'w') as handle:
    handle.write('def broken(:\n')
bad = reloader.reload_now()
assert bad['ok'] is False, bad
assert bad['errors'], bad
assert inst.__class__ is new_cls
assert inst.version() == 200

with open(site_path, 'w') as handle:
    handle.write(source.replace('return 100', 'return 300'))
fixed = reloader.reload_now()
assert fixed['ok'] is True, fixed
assert fixed['errors'] == [], fixed
assert fixed['migrated'] == 1, fixed
assert inst.version() == 300
assert inst.__class__ is not new_cls
final_cls = inst.__class__

# 3. A change of parameters.py reloads the downloaders too and remaps the
# getVideo functions of the live streamers.
old_get_video = ff.getVideoFfmpeg
with open(os.path.join(root, 'parameters.py'), 'a') as handle:
    handle.write("\nSEGMENT_TIME = '2:00:00'\n")
params_result = reloader.reload_now()
assert params_result['ok'] is True, params_result
assert 'parameters' in params_result['reloaded']
assert 'streamonitor.downloaders.ffmpeg' in params_result['reloaded']
assert sys.modules['parameters'].SEGMENT_TIME == '2:00:00'
assert ff.SEGMENT_TIME == '2:00:00'
new_get_video = ff.getVideoFfmpeg
assert new_get_video is not old_get_video
assert inst.getVideo is new_get_video
assert inst.__class__ is not final_cls
assert sys.modules['streamonitor.bot'].LOADED_SITES is original_set

# 4. A manager file is not reloaded; it is reported as requiring a restart.
with open(os.path.join(root, 'streamonitor', 'manager.py'), 'a') as handle:
    handle.write('\n# changed\n')
manager_result = reloader.reload_now()
assert manager_result['ok'] is True, manager_result
assert 'streamonitor/manager.py' in manager_result['restart_required']
assert 'streamonitor.manager' not in manager_result['reloaded']

print('HOT_RELOAD_E2E_OK')
'''


def _make_project(tmp_path):
    import shutil

    project = tmp_path / 'project'
    project.mkdir()
    shutil.copy(os.path.join(APP_ROOT, 'parameters.py'), project / 'parameters.py')
    shutil.copytree(
        os.path.join(APP_ROOT, 'streamonitor'),
        project / 'streamonitor',
        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'),
    )
    (project / 'streamonitor' / 'sites' / 'hot_test_site.py').write_text(_TEMP_SITE)
    return project


def test_hot_reload_in_a_copy_of_the_project(tmp_path):
    project = _make_project(tmp_path)
    script = tmp_path / 'script.py'
    script.write_text(_SCRIPT)
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(project),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, (
        f'stdout:\n{result.stdout}\nstderr:\n{result.stderr}')
    assert 'HOT_RELOAD_E2E_OK' in result.stdout


# --- HTTP API and console -----------------------------------------------

def test_reload_endpoint_requires_csrf_header(client):
    response = client.post('/api/v2/reload', headers={'X-Requested-With': ''})
    assert response.status_code == 403


def test_reload_endpoint_returns_reload_result(client, monkeypatch):
    from streamonitor import hot_reload as reload_module

    calls = []
    payload = {
        'changed': ['streamonitor/sites/myfreecams.py'],
        'reloaded': ['streamonitor.sites.myfreecams'],
        'migrated': 1,
        'restart_required': [],
        'errors': [],
        'ok': True,
    }

    def fake_reload(streamers=None):
        calls.append(streamers)
        return dict(payload)

    monkeypatch.setattr(reload_module, 'reload_now', fake_reload)
    response = client.post('/api/v2/reload')
    assert response.status_code == 200
    data = response.get_json()
    assert data['reloaded'] == payload['reloaded']
    assert data['migrated'] == 1
    assert data['ok'] is True
    assert len(calls) == 1
    assert calls[0] is client.manager.streamers


def test_reload_endpoint_reports_errors(client, monkeypatch):
    from streamonitor import hot_reload as reload_module

    def fake_reload(streamers=None):
        return {
            'changed': ['streamonitor/sites/myfreecams.py'],
            'reloaded': [],
            'migrated': 0,
            'restart_required': [],
            'errors': ['myfreecams.py: SyntaxError: bad'],
            'ok': False,
        }

    monkeypatch.setattr(reload_module, 'reload_now', fake_reload)
    response = client.post('/api/v2/reload')
    assert response.status_code == 207
    data = response.get_json()
    assert data['ok'] is False
    assert data['errors']


def test_console_reload_command(monkeypatch):
    from streamonitor import hot_reload as reload_module
    from streamonitor.manager import Manager

    monkeypatch.setattr(reload_module, 'reload_now', lambda streamers=None: {
        'changed': ['streamonitor/sites/myfreecams.py'],
        'reloaded': ['streamonitor.sites.myfreecams'],
        'migrated': 1,
        'restart_required': [],
        'errors': [],
        'ok': True,
    })
    manager = Manager([])
    reply = manager.execCmd('reload')
    assert 'Reloaded: streamonitor.sites.myfreecams' in reply
    assert '1 streamer(s) moved' in reply

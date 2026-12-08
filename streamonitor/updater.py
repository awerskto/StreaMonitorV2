"""Update the runtime source files from GitHub without a restart.

The updater reads the commit of a branch of the project repository, downloads
its tarball and writes only the runtime files that differ from the ones on
disk. Configuration files (config.json, proxies.json, parameters.py, .env,
keys) are never in the allow list and are refused explicitly, even if a
repository ever tracks a file with such a name.

After writing the files atomically, the hot reload is invoked inside the same
lock that the hot reload watcher uses. Changed sites, downloaders, helpers,
parameters.py and bot.py are applied in place; a recording that is already
running finishes with the old code. Files that need a restart (the managers,
the HTTP API, the updater itself, requirements) are still written to disk and
listed in the result under restart_required.

The update is triggered by the console command "update", by
POST /api/v2/update, or by the background watcher every UPDATE_INTERVAL
seconds (unless UPDATE_ENABLED is off).
"""
import io
import json
import os
import tarfile
import tempfile
import threading
import time
from urllib.parse import quote

import requests

import parameters
import streamonitor.log as log
from streamonitor import hot_reload

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Only these paths of the repository are ever written to the working tree.
ALLOWED_ROOT_FILES = frozenset((
    'Downloader.py',
    'Controller.py',
    'requirements.txt',
    'requirements-dev.txt',
))
ALLOWED_PREFIXES = ('streamonitor/',)

# Files that hold local configuration or secrets. They are never overwritten,
# also when a tarball contains a file with one of these names. parameters.py
# holds local settings (SEGMENT_TIME, paths) and is treated as configuration.
PROTECTED_NAMES = frozenset((
    'config.json',
    'proxies.json',
    'parameters.py',
    'stripchat_mouflon_keys.json',
    '.env',
))
PROTECTED_PREFIXES = ('downloads/', '.cache/', 'stripchat_keys/', '.git/')

# A tarball is a few hundred kilobytes; a large one is not a valid update.
MAX_TARBALL_BYTES = 100 * 1024 * 1024
REQUEST_TIMEOUT = (10, 60)

_state_lock = threading.Lock()
_update_lock = threading.Lock()
_logger = log.Logger('updater').get_logger()
_watcher_started = False


# --- configuration and state ---------------------------------------------

def _config():
    return {
        'enabled': getattr(parameters, 'UPDATE_ENABLED', True),
        'interval': getattr(parameters, 'UPDATE_INTERVAL', 21600),
        'repo': getattr(parameters, 'UPDATE_REPO', 'awerskto/StreaMonitorV2'),
        'branch': getattr(parameters, 'UPDATE_BRANCH', 'main'),
        'token': getattr(parameters, 'UPDATE_TOKEN', '') or '',
    }


def _default_state_path():
    cache_dir = getattr(parameters, 'CACHE_DIR', '')
    if not cache_dir:
        cache_dir = os.path.join(getattr(parameters, 'DOWNLOADS_DIR', 'downloads'),
                                 '.cache')
    return os.path.join(cache_dir, 'updater_state.json')


def _read_state(path):
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(path, state):
    try:
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='.updater-state-', dir=directory)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(state, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as e:
        _logger.warning(f'Could not save the update state: {e}')


# --- file filtering -------------------------------------------------------

def _normalize_rel(path):
    """Clean a repository path; None for an unsafe or empty path."""
    path = (path or '').replace('\\', '/')
    while path.startswith('./'):
        path = path[2:]
    path = path.lstrip('/')
    parts = [part for part in path.split('/') if part and part != '.']
    if not parts or any(part == '..' for part in parts):
        return None
    return '/'.join(parts)


def is_protected(rel_path):
    """Whether a path is a local configuration or secret file."""
    rel = _normalize_rel(rel_path)
    if rel is None:
        return True
    name = rel.rsplit('/', 1)[-1]
    if name in PROTECTED_NAMES or name.startswith('.env'):
        return True
    if 'mouflon_keys' in name or 'stripchat_mouflon' in name:
        return True
    if rel.startswith(PROTECTED_PREFIXES):
        return True
    parts = rel.split('/')
    if any(part in ('downloads', '.cache', 'stripchat_keys', '__pycache__',
                    '.git') for part in parts):
        return True
    return False


def is_allowed(rel_path):
    """Whether the updater may write this repository file."""
    rel = _normalize_rel(rel_path)
    if rel is None or is_protected(rel):
        return False
    if rel in ALLOWED_ROOT_FILES:
        return True
    if not rel.startswith(ALLOWED_PREFIXES):
        return False
    if rel.endswith(('.pyc', '.pyo')):
        return False
    return True


# --- GitHub ---------------------------------------------------------------

def _headers(token):
    headers = {
        'User-Agent': 'StreaMonitor-Updater',
        'Accept': 'application/vnd.github+json',
    }
    if token:
        headers['Authorization'] = f'Bearer {token}'
    return headers


def _fetch_remote_sha(repo, branch, token=''):
    url = f'https://api.github.com/repos/{repo}/commits/{quote(branch, safe="")}'
    response = requests.get(url, headers=_headers(token),
                            timeout=REQUEST_TIMEOUT)
    if response.status_code != 200:
        raise RuntimeError(
            f'GitHub returned HTTP {response.status_code} for {repo}@{branch}')
    data = response.json()
    sha = data.get('sha')
    if not sha:
        raise RuntimeError('GitHub response has no commit sha')
    return sha


def _download_tarball(repo, ref, token=''):
    url = f'https://api.github.com/repos/{repo}/tarball/{quote(ref, safe="")}'
    response = requests.get(url, headers=_headers(token),
                            timeout=REQUEST_TIMEOUT, stream=True)
    if response.status_code != 200:
        response.close()
        raise RuntimeError(
            f'GitHub returned HTTP {response.status_code} for the tarball of {ref}')
    data = io.BytesIO()
    total = 0
    try:
        for chunk in response.iter_content(64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_TARBALL_BYTES:
                raise RuntimeError('The update tarball is too large')
            data.write(chunk)
    finally:
        response.close()
    data.seek(0)
    return data


def _read_tarball(data):
    """Return ({rel: bytes}, protected, ignored) from a GitHub tarball.

    Members are read in memory; nothing is extracted with tarfile, so a
    member name with .. or an absolute path cannot escape the project.
    """
    files = {}
    protected = set()
    ignored = set()
    with tarfile.open(fileobj=data, mode='r:gz') as archive:
        for member in archive:
            if not member.isfile():
                continue
            full = _normalize_rel(member.name)
            if full is None:
                continue
            parts = full.split('/')
            # GitHub wraps the tree in one directory named repo-sha/.
            if len(parts) < 2:
                continue
            rel = _normalize_rel('/'.join(parts[1:]))
            if rel is None:
                continue
            if is_protected(rel):
                protected.add(rel)
                continue
            if not is_allowed(rel):
                ignored.add(rel)
                continue
            stream = archive.extractfile(member)
            if stream is None:
                continue
            files[rel] = stream.read()
    return files, sorted(protected), sorted(ignored)


# --- applying -------------------------------------------------------------

def _empty_result(repo, branch):
    return {
        'ok': True,
        'up_to_date': False,
        'repo': repo,
        'branch': branch,
        'remote_sha': None,
        'applied_sha': None,
        'changed_files': [],
        'unchanged_files': 0,
        'protected_skipped': [],
        'ignored_files': [],
        'reloaded': [],
        'migrated': 0,
        'restart_required': [],
        'requirements_changed': False,
        'warnings': [],
        'errors': [],
    }


def _atomic_write(path, content):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    mode = None
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(prefix='.update-', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode if mode is not None else 0o644)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _notify_update(sha, repo, branch, status, changed=None,
                   restart_required=None):
    """Put the update event into the bell; never break an update."""
    try:
        from streamonitor import notifications
        notifications.notify_update(
            sha, repo=repo, branch=branch, status=status,
            changed=changed, restart_required=restart_required)
    except Exception as e:
        _logger.debug(f'Could not store the update notification: {e}')


def check_update(root=None, state_path=None):
    """Ask GitHub for the current commit without downloading anything."""
    cfg = _config()
    result = _empty_result(cfg['repo'], cfg['branch'])
    state_file = state_path or _default_state_path()
    with _state_lock:
        state = _read_state(state_file)
    try:
        remote_sha = _fetch_remote_sha(cfg['repo'], cfg['branch'], cfg['token'])
    except Exception as e:
        result['ok'] = False
        result['errors'].append(f'check: {e}')
        return result
    result['remote_sha'] = remote_sha
    result['applied_sha'] = state.get('applied_sha')
    same_ref = (state.get('applied_repo') == cfg['repo']
                and state.get('applied_branch') == cfg['branch'])
    result['up_to_date'] = same_ref and state.get('applied_sha') == remote_sha
    if not result['up_to_date']:
        _notify_update(remote_sha, cfg['repo'], cfg['branch'], 'available')
    return result


def apply_update(streamers=None, root=None, state_path=None, force=False):
    """Fetch the configured branch and apply the changed runtime files."""
    with _update_lock:
        return _apply(streamers, root, state_path, force)


def _apply(streamers, root, state_path, force):
    cfg = _config()
    repo, branch, token = cfg['repo'], cfg['branch'], cfg['token']
    root = os.path.abspath(root or APP_ROOT)
    state_file = state_path or _default_state_path()
    result = _empty_result(repo, branch)
    now = time.time()

    with _state_lock:
        state = _read_state(state_file)
    result['applied_sha'] = state.get('applied_sha')
    state.update(repo=repo, branch=branch, last_checked=now)

    try:
        remote_sha = _fetch_remote_sha(repo, branch, token)
    except Exception as e:
        message = f'check: {e}'
        result['ok'] = False
        result['errors'].append(message)
        state['last_error'] = message
        with _state_lock:
            _write_state(state_file, state)
        _logger.warning(f'Update check failed: {e}')
        return result

    result['remote_sha'] = remote_sha
    state['last_remote_sha'] = remote_sha
    same_ref = (state.get('applied_repo') == repo
                and state.get('applied_branch') == branch)
    if not force and same_ref and state.get('applied_sha') == remote_sha:
        result['up_to_date'] = True
        result['applied_sha'] = remote_sha
        state.pop('last_error', None)
        with _state_lock:
            _write_state(state_file, state)
        return result

    try:
        tarball = _download_tarball(repo, remote_sha, token)
    except Exception as e:
        message = f'download: {e}'
        result['ok'] = False
        result['errors'].append(message)
        state['last_error'] = message
        with _state_lock:
            _write_state(state_file, state)
        _logger.warning(f'Update download failed: {e}')
        return result

    try:
        files, protected, ignored = _read_tarball(tarball)
    except Exception as e:
        message = f'archive: {type(e).__name__}: {e}'
        result['ok'] = False
        result['errors'].append(message)
        state['last_error'] = message
        with _state_lock:
            _write_state(state_file, state)
        _logger.warning(f'Update archive is invalid: {e}')
        return result

    result['protected_skipped'] = protected
    result['ignored_files'] = ignored
    changed = []
    unchanged = 0
    errors = result['errors']
    reload_result = None

    # The watcher uses the same lock, so it cannot pick up the files while
    # the update is being written and reload a half-applied tree.
    with hot_reload.reload_lock():
        for rel in sorted(files):
            content = files[rel]
            path = os.path.join(root, rel)
            try:
                with open(path, 'rb') as handle:
                    current = handle.read()
            except FileNotFoundError:
                current = None
            except OSError as e:
                errors.append(f'{rel}: {type(e).__name__}: {e}')
                continue
            if current == content:
                unchanged += 1
                continue
            try:
                _atomic_write(path, content)
                changed.append(rel)
            except Exception as e:
                errors.append(f'{rel}: {type(e).__name__}: {e}')

        if changed:
            try:
                reload_result = hot_reload.reload_now(streamers)
            except Exception as e:
                errors.append(f'reload: {type(e).__name__}: {e}')

    result['changed_files'] = changed
    result['unchanged_files'] = unchanged
    if reload_result:
        result['reloaded'] = reload_result.get('reloaded', [])
        result['migrated'] = reload_result.get('migrated', 0)
        result['restart_required'] = list(
            reload_result.get('restart_required', []))
        for error in reload_result.get('errors', []):
            errors.append(f'reload: {error}')

    changed_requirements = [
        rel for rel in changed
        if rel in ('requirements.txt', 'requirements-dev.txt')
    ]
    result['requirements_changed'] = bool(changed_requirements)
    if changed_requirements:
        result['warnings'].append(
            'Requirements changed: run pip install -r requirements.txt and '
            'restart the application')
        result['restart_required'] = sorted(set(result['restart_required'])
                                            | set(changed_requirements))
    if protected:
        result['warnings'].append(
            'Protected configuration files in the archive were not written: '
            + ', '.join(protected))

    result['ok'] = not errors
    if result['ok']:
        result['up_to_date'] = not changed
        state.update(
            applied_sha=remote_sha,
            applied_repo=repo,
            applied_branch=branch,
            last_applied=now,
        )
        state.pop('last_error', None)
    else:
        state['last_error'] = '; '.join(errors[:3])
    with _state_lock:
        _write_state(state_file, state)

    if changed and result['ok']:
        _notify_update(remote_sha, repo, branch, 'installed',
                       changed=changed,
                       restart_required=result['restart_required'])
    if changed:
        _logger.info(
            f'Update {repo}@{branch} ({remote_sha[:10]}): '
            f'{len(changed)} file(s) written, {len(result["reloaded"])} '
            f'module(s) reloaded')
    if result['restart_required']:
        _logger.warning(
            'The update needs a restart for: '
            + ', '.join(result['restart_required']))
    if errors:
        _logger.error('Update failed: ' + '; '.join(errors))
    return result


def status():
    """Configuration and the last update state, without a network request."""
    cfg = _config()
    state = _read_state(_default_state_path())
    return {
        'enabled': cfg['enabled'],
        'interval': cfg['interval'],
        'repo': cfg['repo'],
        'branch': cfg['branch'],
        'applied_sha': state.get('applied_sha'),
        'last_remote_sha': state.get('last_remote_sha'),
        'last_checked': state.get('last_checked'),
        'last_applied': state.get('last_applied'),
        'last_error': state.get('last_error'),
        'up_to_date': (state.get('applied_sha') is not None
                       and state.get('applied_sha') == state.get('last_remote_sha')),
    }


# --- background watcher ---------------------------------------------------

def start_update_watcher(streamers):
    """Check the configured branch periodically and apply new versions."""
    global _watcher_started
    if _watcher_started:
        return
    _watcher_started = True

    def watch():
        first = True
        while True:
            if not getattr(parameters, 'UPDATE_ENABLED', True):
                time.sleep(60)
                continue
            try:
                interval = int(getattr(parameters, 'UPDATE_INTERVAL', 21600))
            except (TypeError, ValueError):
                interval = 21600
            if interval <= 0:
                time.sleep(60)
                continue
            # The first check runs soon after startup, the next ones at the
            # configured interval.
            delay = min(interval, 60) if first else interval
            first = False
            time.sleep(max(delay, 1))
            if not getattr(parameters, 'UPDATE_ENABLED', True):
                continue
            try:
                result = apply_update(streamers)
                if result.get('errors'):
                    _logger.warning(
                        'Update failed: ' + '; '.join(result['errors']))
            except Exception as e:
                _logger.warning(f'Update watcher error: {e}')

    thread = threading.Thread(target=watch, name='update-watcher', daemon=True)
    thread.start()

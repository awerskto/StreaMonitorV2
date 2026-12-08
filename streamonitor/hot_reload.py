"""Hot reload of the Python files changed on disk.

The application is a long running process with one thread per channel. A
copy of an updated site module or downloader should not require a restart
of the whole container: the changed modules are re-imported in place and
the running streamers are moved to the new classes. A recording that is
already in progress finishes with the old code; the next status check and
the next recording use the new one.

The files that are safe to reload are the site modules, the downloaders,
the proxy helpers, `parameters.py` and `bot.py`. Files of the managers
and the HTTP API are registered once at startup and are reported as
requiring a restart.
"""
from contextlib import contextmanager
import importlib
import importlib.util
import os
import sys
import threading
import time

import streamonitor.log as log
from parameters import HOT_RELOAD_ENABLED, HOT_RELOAD_INTERVAL

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_RELOADABLE_PREFIXES = (
    'streamonitor/sites/',
    'streamonitor/downloaders/',
    'streamonitor/utils/',
)
_RELOADABLE_FILES = (
    'parameters.py',
    'streamonitor/bot.py',
    'streamonitor/disk_budget.py',
)
_CORE_FILES = ('parameters.py', 'streamonitor/bot.py',
               'streamonitor/disk_budget.py')


def _relative(path):
    return path.replace(os.sep, '/')


def is_reloadable(rel_path):
    """Whether a project file can be reloaded in a running process."""
    rel = _relative(rel_path)
    if rel in _RELOADABLE_FILES:
        return True
    if not rel.endswith('.py') or rel.endswith('__init__.py'):
        return False
    return rel.startswith(_RELOADABLE_PREFIXES)


def module_name(rel_path):
    """The import name of a project file, or None for non-Python files."""
    rel = _relative(rel_path)
    if not rel.endswith('.py'):
        return None
    if rel == 'parameters.py':
        return 'parameters'
    return rel[:-3].replace('/', '.')


def _is_site_module(modname):
    return (modname.startswith('streamonitor.sites.')
            and modname != 'streamonitor.sites.__init__')


def _is_downloader_module(modname):
    return modname.startswith('streamonitor.downloaders.')


def _is_core_module(modname):
    return (modname == 'parameters'
            or modname == 'streamonitor.bot'
            or modname == 'streamonitor.disk_budget'
            or _is_downloader_module(modname)
            or modname.startswith('streamonitor.utils.'))


def _drop_bytecode(path):
    """Remove the cached .pyc of a changed file.

    Python validates a cached bytecode file by the modification time in
    whole seconds and the file size. A small edit that keeps the size and
    lands in the same second would otherwise reload the old code.
    """
    try:
        cached = importlib.util.cache_from_source(path)
        os.remove(cached)
    except (OSError, NotImplementedError, ValueError):
        pass


class HotReloader:
    """Detects changed files and applies them to the running process."""

    def __init__(self, root=None):
        self.root = os.path.abspath(root or APP_ROOT)
        self.streamers = []
        self._baseline = None
        self._failed = {}
        self._lock = threading.RLock()
        self._logger = log.Logger('hot_reload').get_logger()

    # --- scanning -------------------------------------------------------

    def scan(self):
        """Return {relative path: (mtime_ns, size)} for the project files."""
        found = {}
        root_files = []
        try:
            for name in os.listdir(self.root):
                if name.endswith('.py') and os.path.isfile(os.path.join(self.root, name)):
                    root_files.append(os.path.join(self.root, name))
        except OSError:
            pass
        files = list(root_files)
        package = os.path.join(self.root, 'streamonitor')
        for base, dirs, names in os.walk(package):
            dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git')]
            for name in names:
                if name.endswith('.py'):
                    files.append(os.path.join(base, name))
        for path in files:
            try:
                stat = os.stat(path)
            except OSError:
                continue
            rel = _relative(os.path.relpath(path, self.root))
            found[rel] = (stat.st_mtime_ns, stat.st_size)
        return found

    def baseline(self):
        """Remember the current files as the state already loaded."""
        with self._lock:
            if self._baseline is None:
                self._baseline = self.scan()
            return dict(self._baseline)

    def configure(self, streamers):
        """Attach the streamer list and take the startup baseline once."""
        with self._lock:
            self.streamers = streamers
            if self._baseline is None:
                self._baseline = self.scan()

    # --- reload ---------------------------------------------------------

    def reload_now(self, streamers=None):
        """Reload the files that changed since the last snapshot.

        A manual reload ignores an earlier import failure, so the user can
        fix a file and try again without restarting.
        """
        with self._lock:
            if streamers is not None:
                self.streamers = streamers
            current = self.scan()
            if self._baseline is None:
                self._baseline = current
                return self._empty_result()
            result = self._apply(current, self.streamers or [], force=True)
            self._baseline = current
            return result

    def reload_if_changed(self):
        """Called by the watcher with the streamer list it was started with."""
        with self._lock:
            current = self.scan()
            if self._baseline is None:
                self._baseline = current
                return None
            if current == self._baseline:
                return None
            result = self._apply(current, self.streamers or [])
            self._baseline = current
            return result

    def reload_after_stable(self, pending, current):
        """Apply a change only when two consecutive scans agree.

        A copy over an existing file is not atomic: the first poll can see
        a half written file. Waiting for one more identical scan avoids
        importing it in that state.
        """
        with self._lock:
            if self._baseline is None:
                self._baseline = current
                return None, None
            if current == self._baseline:
                return None, None
            if pending is not None and pending == current:
                result = self._apply(current, self.streamers or [])
                self._baseline = current
                return result, None
            return None, current

    def poll(self, pending):
        """One watcher tick: scan and apply under the reload lock.

        The updater holds the same lock while it writes new files, so a
        watcher tick never sees a half-written update.
        """
        with self._lock:
            current = self.scan()
            return self.reload_after_stable(pending, current)

    @staticmethod
    def _empty_result():
        return {
            'changed': [],
            'reloaded': [],
            'migrated': 0,
            'restart_required': [],
            'errors': [],
            'ok': True,
        }

    def _apply(self, current, streamers, force=False):
        previous = self._baseline or {}
        changed = sorted(rel for rel, state in current.items()
                         if previous.get(rel) != state)
        removed = sorted(rel for rel in previous if rel not in current)
        result = self._empty_result()
        result['changed'] = changed

        # A file that failed to import is not retried until it changes
        # again, otherwise the watcher would log the same error forever.
        fresh = []
        for rel in changed:
            state = current.get(rel)
            if not force and self._failed.get(rel) == state:
                continue
            fresh.append(rel)

        restart_required = []
        reload_files = []
        for rel in fresh:
            if is_reloadable(rel):
                reload_files.append(rel)
            else:
                restart_required.append(rel)
        # Deleting a module is not something the in-process reload can
        # undo; it needs a restart.
        restart_required.extend(removed)
        result['restart_required'] = sorted(set(restart_required))

        errors = result['errors']
        valid_files = []
        for rel in reload_files:
            path = os.path.join(self.root, rel)
            try:
                with open(path, 'rb') as handle:
                    source = handle.read()
                compile(source, path, 'exec')
                _drop_bytecode(path)
                valid_files.append(rel)
            except Exception as e:
                message = f'{rel}: {type(e).__name__}: {e}'
                errors.append(message)
                self._failed[rel] = current.get(rel)

        if not valid_files:
            if result['restart_required']:
                self._logger.warning(
                    'Changed files require a restart: '
                    + ', '.join(result['restart_required']))
            if errors:
                self._logger.error('Hot reload failed: ' + '; '.join(errors))
            result['ok'] = not errors
            return result

        reloaded, migrated, module_errors = self._reload_modules(
            valid_files, streamers)
        result['reloaded'] = reloaded
        result['migrated'] = migrated
        errors.extend(module_errors)
        for rel in valid_files:
            modname = module_name(rel)
            if modname in reloaded:
                self._failed.pop(rel, None)
            else:
                self._failed[rel] = current.get(rel)
        result['ok'] = not errors
        if reloaded:
            self._logger.info(
                'Reloaded without a restart: ' + ', '.join(reloaded)
                + (f' ({migrated} streamer(s) moved)' if migrated else ''))
        if result['restart_required']:
            self._logger.warning(
                'Changed files require a restart: '
                + ', '.join(result['restart_required']))
        if errors:
            self._logger.error('Hot reload failed: ' + '; '.join(errors))
        return result

    def _reload_modules(self, files, streamers):
        import streamonitor.bot as bot_module

        loaded_sites = bot_module.LOADED_SITES
        requested = []
        for rel in files:
            modname = module_name(rel)
            if not modname or modname in requested:
                continue
            # New files of sites and downloaders are imported for the first
            # time; changed files must already be loaded to matter.
            if modname in sys.modules or rel.startswith('streamonitor/sites/'):
                requested.append(modname)

        core = any(_is_core_module(name) for name in requested)
        modules = set(requested)
        if core:
            if 'streamonitor.bot' in sys.modules:
                modules.add('streamonitor.bot')
            if 'streamonitor.disk_budget' in sys.modules:
                modules.add('streamonitor.disk_budget')
            for name in list(sys.modules):
                if _is_downloader_module(name):
                    modules.add(name)
                elif _is_site_module(name):
                    modules.add(name)

        def order(name):
            if name == 'parameters':
                return (0, name)
            if name == 'streamonitor.disk_budget':
                return (1, name)
            if name.startswith('streamonitor.utils.'):
                return (2, name)
            if _is_downloader_module(name):
                return (3, name)
            if name == 'streamonitor.bot':
                return (4, name)
            if _is_site_module(name):
                return (5, name)
            return (6, name)

        ordered = sorted(modules, key=order)
        old_functions = {}
        for name in ordered:
            if _is_downloader_module(name) and name in sys.modules:
                old_functions[name] = dict(sys.modules[name].__dict__)

        reloaded = []
        errors = []
        class_map = {}
        function_map = {}

        for name in ordered:
            is_site = _is_site_module(name)
            is_bot = name == 'streamonitor.bot'
            module = sys.modules.get(name)
            old_site_classes = {}
            if is_site:
                old_site_classes = {cls.__name__: cls for cls in list(loaded_sites)
                                    if getattr(cls, '__module__', None) == name}
            before_set = set(loaded_sites)
            if module is None:
                try:
                    module = importlib.import_module(name)
                    reloaded.append(name)
                except Exception as e:
                    errors.append(f'{name}: {type(e).__name__}: {e}')
                    continue
            else:
                saved = dict(module.__dict__)
                try:
                    module = importlib.reload(module)
                    reloaded.append(name)
                except Exception as e:
                    module.__dict__.clear()
                    module.__dict__.update(saved)
                    if is_site:
                        loaded_sites.clear()
                        loaded_sites.update(before_set)
                    errors.append(f'{name}: {type(e).__name__}: {e}')
                    continue

            if is_bot:
                # Other modules imported Bot and LOADED_SITES by value at
                # startup. Keep the same set object so their references see
                # the new site classes, and point the class references to
                # the freshly reloaded Bot.
                module.LOADED_SITES = loaded_sites
                self._rebind_bot(module, loaded_sites)
            elif is_site:
                added = loaded_sites - before_set
                for old_cls in old_site_classes.values():
                    loaded_sites.discard(old_cls)
                for new_cls in list(added):
                    if getattr(new_cls, '__module__', None) != name:
                        continue
                    old_cls = old_site_classes.get(new_cls.__name__)
                    if old_cls is not None and old_cls is not new_cls:
                        class_map[old_cls] = new_cls
                package = sys.modules.get('streamonitor.sites')
                if package is not None:
                    for old_name, old_cls in old_site_classes.items():
                        if getattr(package, old_name, None) is old_cls:
                            replacement = None
                            for new_cls in added:
                                if getattr(new_cls, '__module__', None) == name \
                                        and new_cls.__name__ == old_name:
                                    replacement = new_cls
                                    break
                            if replacement is not None:
                                setattr(package, old_name, replacement)
            elif _is_downloader_module(name) and name in old_functions:
                old_dict = old_functions[name]
                for attr, old_value in old_dict.items():
                    if not callable(old_value) or attr.startswith('__'):
                        continue
                    new_value = getattr(module, attr, None)
                    if callable(new_value) and new_value is not old_value:
                        function_map[old_value] = new_value

        migrated = 0
        if class_map:
            for streamer in list(streamers or []):
                new_cls = class_map.get(streamer.__class__)
                if new_cls is None or new_cls is streamer.__class__:
                    continue
                try:
                    streamer.__class__ = new_cls
                    migrated += 1
                except TypeError as e:
                    errors.append(
                        f'{streamer.username}: cannot move to the new class: {e}')
        if function_map:
            for streamer in list(streamers or []):
                current = getattr(streamer, 'getVideo', None)
                replacement = function_map.get(current)
                if replacement is not None and replacement is not current:
                    try:
                        streamer.getVideo = replacement
                    except Exception:
                        pass

        return reloaded, migrated, errors

    @staticmethod
    def _rebind_bot(bot_module, loaded_sites):
        """Update modules that hold the old Bot/LOADED_SITES objects."""
        for modname in (
            'streamonitor.config',
            'streamonitor.manager',
            'streamonitor.managers.bulk_status_manager',
            'streamonitor.managers.httpmanager.api_v2',
        ):
            module = sys.modules.get(modname)
            if module is None:
                continue
            if hasattr(module, 'Bot'):
                module.Bot = bot_module.Bot
            if hasattr(module, 'LOADED_SITES'):
                module.LOADED_SITES = loaded_sites


_reloader = HotReloader()
_watcher_started = False


def configure_reloader(streamers):
    """Take the startup snapshot and attach the streamer list."""
    _reloader.configure(streamers)


def reload_now(streamers=None):
    """Reload changed files immediately (API, console, scripts)."""
    return _reloader.reload_now(streamers)


@contextmanager
def reload_lock():
    """Hold the reload lock while changing files on disk.

    The updater writes the new files inside this block and calls
    reload_now() before releasing it, so the watcher cannot reload a
    partial update.
    """
    with _reloader._lock:
        yield


def start_reload_watcher(streamers):
    """Start the background watcher that applies changes on its own."""
    global _watcher_started
    if not HOT_RELOAD_ENABLED or _watcher_started:
        return
    _watcher_started = True
    _reloader.configure(streamers)

    def watch():
        pending = None
        while True:
            # The interval is read from the module on every pass, so a new
            # value of parameters.py takes effect after the reload.
            parameters = sys.modules.get('parameters')
            interval = getattr(parameters, 'HOT_RELOAD_INTERVAL', HOT_RELOAD_INTERVAL)
            time.sleep(max(interval, 0.5))
            try:
                _result, pending = _reloader.poll(pending)
            except Exception as e:
                _reloader._logger.warning(f'Hot reload watcher error: {e}')

    thread = threading.Thread(target=watch, name='hot-reload', daemon=True)
    thread.start()

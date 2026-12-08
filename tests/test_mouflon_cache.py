"""The cache of the keys of StripChat is optional.

The keys are not part of the repository: the application fetches them from
the remote repository and writes them into a local cache. The cache is a
convenience, not a requirement, and the places it can live in are not
always the same: a mount of a file that does not exist yet turns into a
directory, and then the cache cannot be written at all.
"""
import importlib
import json
import os
import sys

import pytest

MODULE = 'streamonitor.sites.stripchat'


def load_module(monkeypatch, cache_file):
    """Load the module of StripChat with the given place of the cache."""
    monkeypatch.setenv('STRMNTR_MOUFLON_KEYS_FILE', cache_file)
    sys.modules.pop(MODULE, None)
    return importlib.import_module(MODULE)


def test_cache_in_a_directory_is_not_a_crash(tmp_path, monkeypatch):
    """A directory in the place of the cache must not stop the application."""
    cache = tmp_path / 'keys.json'
    cache.mkdir()
    module = load_module(monkeypatch, str(cache))
    StripChat = module.StripChat

    assert StripChat._mouflon_keys in (None, {})

    # Writing into the directory is not possible, but it must not raise.
    assert StripChat._saveMouflonKeys() is False
    assert StripChat._cacheMouflonKey('pkey', 'pdkey') is None
    assert StripChat._mouflon_keys['pkey'] == 'pdkey'


def test_cache_in_a_file_is_read_and_written(tmp_path, monkeypatch):
    """The cache of an earlier run is used and refreshed."""
    cache = tmp_path / 'keys.json'
    cache.write_text(json.dumps({'pkey': 'pdkey'}))
    module = load_module(monkeypatch, str(cache))
    StripChat = module.StripChat

    assert StripChat._mouflon_keys['pkey'] == 'pdkey'

    StripChat._cacheMouflonKey('other', 'another')
    stored = json.loads(cache.read_text())
    assert stored['pkey'] == 'pdkey'
    assert stored['other'] == 'another'


def test_missing_cache_is_no_problem(tmp_path, monkeypatch):
    """Without a cache the keys are fetched from the remote repository."""
    cache = tmp_path / 'does-not-exist.json'
    module = load_module(monkeypatch, str(cache))
    StripChat = module.StripChat

    assert StripChat._mouflon_keys in (None, {})
    assert not cache.exists()


def test_the_cache_is_not_part_of_the_repository():
    """The keys must not be published."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ignore = os.path.join(root, '.gitignore')
    with open(ignore) as handle:
        rules = handle.read()
    assert 'stripchat_mouflon_keys.json' in rules

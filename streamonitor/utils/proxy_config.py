"""Per-streamer proxy assignment.

The file `proxies.json` in the application root maps a streamer to a proxy
server, so recordings of channels that block the region of this server can
run through a server in an allowed region:

    {
        "Chaturbate/_happymeal": "http://1.2.3.4:8080",
        "_happymeal":            ["http://a:8080", "http://b:8080"],
        "site:MyFreeCams":       "http://c:8080",
        "*":                     null
    }

A key may be "<Site>/<username>" (the site name or its slug), a bare
"<username>", "site:<Site>" for a whole site, or "*" for everything else.
A value is one proxy URL or a list of them; for a list the entry is chosen
by a stable hash of the username, so a channel always gets the same server
and the load is spread over the pool.

The file is reloaded when its modification time changes; nothing here ever
throws — a broken file simply means "no proxy".
"""
import json
import os
import threading

# Relative to the working directory, like config.json.
_PROXY_FILE = 'proxies.json'

_lock = threading.Lock()
_cache = None
_mtime = -1.0


def _load():
    """Return the mapping, reloading the file when it changed. Never throws."""
    global _cache, _mtime
    with _lock:
        try:
            mtime = os.path.getmtime(_PROXY_FILE)
        except OSError:
            mtime = None
        if _cache is None or mtime != _mtime:
            try:
                with open(_PROXY_FILE, encoding='utf-8') as handle:
                    data = json.load(handle)
                _cache = data if isinstance(data, dict) else {}
            except Exception:
                _cache = {}
            _mtime = mtime
        return _cache


def _pick(entry, username):
    """One proxy out of a string or a list, stable for the same channel."""
    if isinstance(entry, list):
        entry = [e for e in entry if isinstance(e, str) and e.strip()]
        if not entry:
            return None
        return entry[hash(username) % len(entry)]
    return entry if isinstance(entry, str) and entry.strip() else None


def get_proxy(username, site=None, siteslug=None):
    """The proxy URL for a streamer, or None.

    The keys are tried from the most specific to the least: site and name,
    slug and name, just the name, the whole site, everything.
    """
    data = _load()
    keys = []
    if site:
        keys.append(f'{site}/{username}')
    if siteslug and siteslug != site:
        keys.append(f'{siteslug}/{username}')
    keys.append(username)
    if site:
        keys.append(f'site:{site}')
    if siteslug and siteslug != site:
        keys.append(f'site:{siteslug}')
    keys.append('*')
    for key in keys:
        if key in data and not key.startswith('_') and key != POOL_KEY:
            return _pick(data[key], username)
    return None


# --- the panel: the pool, the metadata and the tests ----------------------

META_KEY = '_servers_meta'
POOL_KEY = '_pool'


def load_full():
    """The rules, the pool and the test metadata, split for the interface."""
    data = dict(_load())
    meta = data.pop(META_KEY, {})
    pool = data.pop(POOL_KEY, [])
    data = {k: v for k, v in data.items() if not k.startswith('_')}
    if not isinstance(meta, dict):
        meta = {}
    if not isinstance(pool, list):
        pool = []
    return {'rules': data, 'pool': pool, 'meta': meta}


def save(rules, pool, meta):
    """Write the whole file atomically, so a reader never sees half of it."""
    with _lock:
        payload = {META_KEY: meta, POOL_KEY: pool, **rules}
        tmp = _PROXY_FILE + '.part'
        with open(tmp, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, indent=2)
        os.replace(tmp, _PROXY_FILE)
        # Reload on the next read.
        global _cache, _mtime
        _mtime = -1.0
    return True


def test_proxy(url, room=None, timeout=12):
    """Reachability, the exit country and, optionally, a room of the site.

    Returns a dict: {ok, country, latency, room_status, has_url, error}.
    `ok` means the country was resolved; the room result is reported apart.
    """
    import time as _time
    import requests as _requests
    result = {'url': url, 'ok': False, 'country': None, 'latency': None,
              'room_status': None, 'has_url': False, 'error': None}
    proxies = {'http': url, 'https': url}
    started = _time.time()
    try:
        geo = _requests.get('http://ip-api.com/json/?fields=countryCode,query',
                            proxies=proxies, timeout=9)
        result['country'] = geo.json().get('countryCode')
        result['ok'] = bool(result['country'])
    except Exception as e:
        result['error'] = f'{type(e).__name__}: {e}'[:120]
        return result
    result['latency'] = round(_time.time() - started, 1)
    if room:
        try:
            response = _requests.post(
                'https://chaturbate.com/get_edge_hls_url_ajax/',
                headers={'User-Agent': 'Mozilla/5.0', 'X-Requested-With': 'XMLHttpRequest'},
                data={'room_slug': room, 'bandwidth': 'high'},
                proxies=proxies, timeout=timeout)
            info = response.json()
            result['room_status'] = info.get('room_status')
            result['has_url'] = bool(info.get('url'))
        except Exception as e:
            result['error'] = f'{type(e).__name__}: {e}'[:120]
    return result


def get_proxy_list(username, site=None, siteslug=None):
    """Every proxy of a channel, in the order of the file.

    A single URL becomes a one element list, so the failover has the same
    shape for both file styles. None when the channel has no proxy.
    """
    data = dict(_load())
    keys = []
    if site:
        keys.append(f'{site}/{username}')
    if siteslug and siteslug != site:
        keys.append(f'{siteslug}/{username}')
    keys.append(username)
    if site:
        keys.append(f'site:{site}')
    if siteslug and siteslug != site:
        keys.append(f'site:{siteslug}')
    keys.append('*')
    for key in keys:
        if key in data and not key.startswith('_') and key != POOL_KEY:
            entry = data[key]
            if isinstance(entry, list):
                return [e for e in entry if isinstance(e, str) and e.strip()]
            if isinstance(entry, str) and entry.strip():
                return [entry]
            return []
    return []


def next_proxy(username, site=None, siteslug=None, failed=None):
    """The server that should be tried after `failed` died.

    The list of the channel is walked from the server that failed; None when
    there is no other one left (a single entry, or the wrap is disabled).
    """
    pool = get_proxy_list(username, site, siteslug)
    if not pool:
        # A channel without its own proxy list does not rotate: the shared
        # pool is for the channels that opted in, not for the others.
        return None
    if failed and failed not in pool:
        tried_extra = True
    # The rotation wraps inside the channel list first: a server that comes
    # back gets tried again.
    if len(pool) >= 2:
        if failed and failed in pool:
            return pool[(pool.index(failed) + 1) % len(pool)]
        return pool[0]
    # A single own server: the shared pool takes over after it.
    shared = []
    if isinstance(_load().get(POOL_KEY), list):
        shared = [e for e in _load()[POOL_KEY] if isinstance(e, str) and e.strip()]
    for candidate in shared:
        if candidate != failed:
            return candidate
    # The shared pool is used up as well: back to the own first.
    if failed and pool[0] != failed:
        return pool[0]
    return None

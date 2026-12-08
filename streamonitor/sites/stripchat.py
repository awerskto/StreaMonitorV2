import itertools
import json
import os
import os.path
import random
import re
import requests
import base64
import hashlib
import threading

from streamonitor.bot import RoomIdBot
from streamonitor.downloaders.hls import getVideoNativeHLS
from streamonitor.enums import Status, Gender, COUNTRIES


class StripChat(RoomIdBot):
    site = 'StripChat'
    siteslug = 'SC'

    bulk_update = True
    _static_data = None
    # The cache is optional: the keys are fetched from the remote repository
    # when they are missing. Its place can be changed with the environment
    # variable, because a mount of a file that does not exist yet turns into
    # a directory.
    _mouflon_cache_filename = os.environ.get(
        'STRMNTR_MOUFLON_KEYS_FILE', 'stripchat_mouflon_keys.json')
    _mouflon_keys: dict = None
    _keystream_keys: dict = None
    # The channels run in their own threads and they all ask for the key of
    # their session at the same moment.
    _keys_lock = threading.Lock()
    _cached_keys: dict[str, bytes] = None
    _remote_keys_attempted = False
    _KEYS_REMOTE_URL = 'https://raw.githubusercontent.com/kesamom/stripchat_mouflon/main/stripchat_mouflon_keys.json'
    # The public list of the keystreams: it holds the first half of the
    # keystream of every session, which is enough to read the segments.
    _KEYSTREAM_REMOTE_URL = 'https://files.ctbrec.com/keys.json'
    _PRIVATE_STATUSES = frozenset(["private", "groupShow", "p2p", "virtualPrivate", "p2pVoice"])
    _OFFLINE_STATUSES = frozenset(["off", "idle"])

    _GENDER_MAP = {
        'female': Gender.FEMALE,
        'male': Gender.MALE,
        'maleFemale': Gender.BOTH
    }

    if os.path.isfile(_mouflon_cache_filename):
        try:
            with open(_mouflon_cache_filename) as f:
                content = f.read().strip()
            # The file ships empty: the keys are not part of the repository.
            if content:
                if not isinstance(_mouflon_keys, dict):
                    _mouflon_keys = {}
                _mouflon_keys.update(json.loads(content))
                print('Loaded StripChat mouflon key cache')
        except Exception as e:
            print('Error loading mouflon key cache:', e)

    def __init__(self, username, room_id=None):
        if StripChat._static_data is None:
            StripChat._static_data = {}
            try:
                self.getInitialData()
            except Exception as e:
                print('Error initializing StripChat static data:', e)

        super().__init__(username, room_id)
        self._id = None
        self.vr = False
        self.getVideo = lambda _, url, filename: getVideoNativeHLS(self, url, filename, StripChat.m3u_decoder)

    @classmethod
    def getInitialData(cls):
        session = requests.Session()
        r = session.get('https://stripchat.com/api/front/v3/config/static', headers=cls.headers)
        if r.status_code != 200:
            raise Exception("Failed to fetch static data from StripChat")
        StripChat._static_data = r.json().get('static')

    @classmethod
    def m3u_decoder(cls, content):
        _mouflon_filename = 'media.mp4'

        def _decode(encrypted_b64: str, key) -> str:
            if isinstance(key, bytes):
                # The keystream is known already, no hash is needed.
                hash_bytes = key
            else:
                if cls._cached_keys is None:
                    cls._cached_keys = {}
                hash_bytes = cls._cached_keys[key] if key in cls._cached_keys \
                    else cls._cached_keys.setdefault(key, hashlib.sha256(key.encode("utf-8")).digest())
            encrypted_data = base64.b64decode(encrypted_b64 + "==")
            return bytes(a ^ b for (a, b) in zip(encrypted_data, itertools.cycle(hash_bytes))).decode("utf-8")

        psch, pkey, pdkey = StripChat._getMouflonFromM3U(content)
        if pdkey is None and pkey:
            # The key is not known, but the keystream of the session may be.
            pdkey = StripChat.getMouflonKeystream(pkey)

        if psch == 'v1':
            _mouflon_file_attr = "#EXT-X-MOUFLON:FILE:"
        elif psch == 'v2':
            _mouflon_file_attr = "#EXT-X-MOUFLON:URI:"
        else:
            return None

        if pdkey is None:
            return None

        decoded = ''
        lines = content.splitlines()
        last_decoded_file = None
        for line in lines:
            if line.startswith(_mouflon_file_attr):
                if psch == 'v1':
                    last_decoded_file = _decode(line[len(_mouflon_file_attr):], pdkey)
                elif psch == 'v2':
                    uri = line[len(_mouflon_file_attr):]
                    encoded_part = uri.split('_')[-2]
                    decoded_part = _decode(encoded_part[::-1], pdkey)
                    last_decoded_file = uri.replace(encoded_part, decoded_part).split('/', maxsplit=4)[4]
            elif line.endswith(_mouflon_filename) and last_decoded_file:
                decoded += (line.replace(_mouflon_filename, last_decoded_file)) + '\n'
                last_decoded_file = None
            else:
                decoded += line + '\n'
        return decoded

    @classmethod
    def getMouflonDecKey(cls, pkey):
        if cls._mouflon_keys is None:
            cls._mouflon_keys = {}
        if pkey in cls._mouflon_keys:
            return cls._mouflon_keys[pkey]
        # Unknown key: refresh the community-maintained key set once (self-heals on rotation).
        #
        # The channels run in their own threads, so the refresh has to be
        # guarded: without the lock the second channel sees the flag of the
        # first one, looks into the empty set and gives up, although the
        # keys arrive a moment later.
        with cls._keys_lock:
            if pkey in cls._mouflon_keys:
                return cls._mouflon_keys[pkey]
            if not cls._remote_keys_attempted:
                cls._remote_keys_attempted = True
                try:
                    r = requests.get(cls._KEYS_REMOTE_URL, timeout=10)
                    if r.status_code == 200:
                        remote_keys = r.json()
                        if isinstance(remote_keys, dict) and remote_keys:
                            cls._mouflon_keys.update(remote_keys)
                            cls._saveMouflonKeys()
                            print('[SC] Updated mouflon keys from remote repository')
                except Exception as _e:
                    print('[SC] Failed to update mouflon keys remotely:', _e)
            if pkey in cls._mouflon_keys:
                return cls._mouflon_keys[pkey]
        # Fallback: best-effort live extraction from StripChat's JS bundle
        # (works on pre-obfuscation bundles; fails cleanly otherwise).
        pdkey = cls._tryLiveExtractMouflonKey(pkey)
        if pdkey:
            cls._mouflon_keys[pkey] = pdkey
            print(f'[SC] Auto-extracted mouflon key for pkey "{pkey}"')
            return pdkey
        # Last resort: the public list of the keystreams. It does not hold
        # the key itself, but the first half of the keystream, which is
        # enough for the sixteen bytes of the name of the segment.
        keystream = cls.getMouflonKeystream(pkey)
        if keystream:
            print(f'[SC] Using the public keystream for pkey "{pkey}"')
            return keystream
        print(f'[SC] pkey "{pkey}" not in stripchat_mouflon_keys.json and '
              f'remote/auto-extract failed. Add manually.')
        return None

    @classmethod
    def _mouflonModuleUrl(cls):
        """The url of the module of the player.

        The module is loaded from an external origin and its version
        changes with the player. The origin is in the config of the api, the
        version is in the page — the config of the api does not carry it any
        more.
        """
        # The site answers with an empty body when the request does not look
        # like a browser.
        headers = {
            **cls.headers,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.9',
        }
        try:
            r = requests.get('https://stripchat.com/api/front/v3/config/static',
                             headers=headers, timeout=15)
            static = r.json().get('static') or {}
            origin = ((static.get('featureSettings') or {})
                      .get('MMPExternalSourceOrigin') or '')
            version = ((static.get('playerModuleExternalLoading') or {})
                       .get('mmpVersion') or '')
        except Exception as e:
            print(f'[SC] Could not read the player config: {e}')
            return None
        if not origin:
            return None
        if not version:
            # The version is only in the page.
            try:
                page = requests.get('https://stripchat.com/', headers=headers, timeout=15).text
                m = re.search(r'playerModuleExternalLoading[^}]{0,80}?mmpVersion["\\]*:["\\]*"([^"\\]+)"', page)
                version = m.group(1) if m else ''
            except Exception as e:
                print(f'[SC] Could not read the player version: {e}')
                return None
        if not version:
            return None
        return f'{origin}/{version}/main.js'

    @classmethod
    def _tryLiveExtractMouflonKey(cls, pkey):
        """Look for the key of the session in the module of the player.

        The module encodes its strings with a base64 whose alphabet starts
        with the lower case letters. The key of the session sits next to the
        public one, so the neighbourhood of the public key is searched.
        """
        url = cls._mouflonModuleUrl()
        if not url:
            return None
        try:
            s = requests.Session()
            s.headers.update(cls.headers)
            module = s.get(url, timeout=20).text
            if not module:
                return None
            table = cls._mouflonStringTable(module)
            if not table:
                return None
            # The public key is in the code as it is.
            m = re.search(r'searchParams\.set\("pkey","([^"]+)"\)', module)
            if not m:
                return None
            index = module.find(m.group(1))
            neighbourhood = module[max(0, index - 800):index + 800]
            for number in re.findall(r'Rr\((\d+)\)', neighbourhood):
                position = int(number) - 254
                if 0 <= position < len(table):
                    plain = cls._decodeMouflonString(table[position])
                    if plain and plain != pkey and plain.isalnum() and 12 <= len(plain) <= 32:
                        return plain
        except Exception as e:
            print(f'[SC] _tryLiveExtractMouflonKey error: {e}')
        return None

    @staticmethod
    def _mouflonStringTable(module):
        """The table of the encoded strings of the module."""
        m = re.search(r'function Tr\(\)\{var e=\[', module)
        if not m:
            return []
        start = m.end() - 1
        depth = 0
        end = start
        while end < len(module):
            if module[end] == '[':
                depth += 1
            elif module[end] == ']':
                depth -= 1
                if depth == 0:
                    break
            end += 1
        return re.findall(r'"([^"]*)"', module[start:end + 1])

    @staticmethod
    def _decodeMouflonString(value):
        """The base64 of the module: the same alphabet, starting lower case.

        The module builds the string without the padding, so it has to be
        added back before the decoding.
        """
        alphabet = ('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'
                    '0123456789+/=')
        shifted = value.translate(str.maketrans(
            alphabet,
            'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/='))
        shifted += '=' * (-len(shifted) % 4)
        try:
            return base64.b64decode(shifted).decode('utf-8', 'replace')
        except Exception:
            return ''

    @staticmethod
    def _getMouflonFromM3U(m3u8_doc):
        _start = 0
        _needle = '#EXT-X-MOUFLON:'
        while _needle in (_doc := m3u8_doc[_start:]):
            _mouflon_start = _doc.find(_needle)
            if _mouflon_start > 0:
                _mouflon = _doc[_mouflon_start:m3u8_doc.find('\n', _mouflon_start)].strip().split(':')
                psch = _mouflon[2]
                pkey = _mouflon[3]
                # The tag carries the key of the session as well. When it is
                # there, the key is used right away and cached, so the
                # application does not depend on the key list of somebody
                # else.
                pdkey = StripChat._pdkeyFromTag(_mouflon, pkey)
                if not pdkey:
                    pdkey = StripChat.getMouflonDecKey(pkey)
                if pdkey:
                    return psch, pkey, pdkey
            _start += _mouflon_start + len(_needle)
        return None, None, None

    @staticmethod
    def _pdkeyFromTag(parts, pkey):
        """The decryption key of the session, when the tag carries it.

        The tag looks like `#EXT-X-MOUFLON:FILE:<something>:<scheme>:<key>`
        and the parts after the key are the decryption key and the
        parameters of the request. A key is sixteen characters of letters
        and digits.
        """
        for part in parts[4:]:
            part = part.strip()
            if len(part) != 16 or not part.isalnum() or part == pkey:
                continue
            return part
        return None

    @classmethod
    def _saveMouflonKeys(cls):
        """Write the key set into the local cache file.

        The cache is optional: the keys are fetched from the remote
        repository when they are missing. A mount of a file that does not
        exist yet turns into a directory, so the path is checked before
        anything is written.
        """
        if os.path.isdir(cls._mouflon_cache_filename):
            return False
        try:
            with open(cls._mouflon_cache_filename, 'w') as f:
                json.dump(cls._mouflon_keys, f, indent=2)
            return True
        except Exception as e:
            print('[SC] Could not cache the mouflon keys:', e)
            return False

    @classmethod
    def _cacheMouflonKey(cls, pkey, pdkey):
        """Remember the key of the session in the local cache."""
        if not pkey or not pdkey:
            return
        if cls._mouflon_keys is None:
            cls._mouflon_keys = {}
        if cls._mouflon_keys.get(pkey) == pdkey:
            return
        cls._mouflon_keys[pkey] = pdkey
        cls._saveMouflonKeys()

    @classmethod
    def _fetchKeystreamKeys(cls):
        """Fetch the keystreams of the sessions from the public list.

        The list of the community holds the first half of the keystream of
        every session (thirty-two bytes of the hash of the key) instead of
        the key itself. That is enough to read the segments: the fragment
        of the name of the file is sixteen bytes long, so the first half
        of the keystream covers it completely.

        The list is a fallback: it is used only when the key itself is not
        known, because the key allows the whole keystream.
        """
        if cls._keystream_keys is not None:
            return cls._keystream_keys
        cls._keystream_keys = {}
        try:
            r = requests.get(cls._KEYSTREAM_REMOTE_URL, timeout=10)
            if r.status_code == 200:
                data = r.json()
                mapping = data.get('mouflonKeyMapping') if isinstance(data, dict) else None
                if isinstance(mapping, dict):
                    for pkey, keystream in mapping.items():
                        if isinstance(keystream, str) and len(keystream) >= 32:
                            try:
                                cls._keystream_keys[pkey] = bytes.fromhex(keystream[:64])
                            except ValueError:
                                continue
        except Exception as e:
            print('[SC] Failed to fetch the mouflon keystreams:', e)
        return cls._keystream_keys

    @classmethod
    def getMouflonKeystream(cls, pkey):
        """The keystream of the session, when the key itself is not known."""
        if not pkey:
            return None
        keystreams = cls._fetchKeystreamKeys()
        return keystreams.get(pkey)

    def getWebsiteURL(self):
        return "https://stripchat.com/" + self.username

    def getVideoUrl(self):
        return self.getWantedResolutionPlaylist(None)

    def getPlaylistVariants(self, url):
        url = "https://edge-hls.{host}/hls/{id}{vr}/master/{id}{vr}{auto}.m3u8".format(
                host='doppiocdn.' + random.choice(['org', 'com', 'net']),
                id=self.room_id,
                vr='_vr' if self.vr else '',
                auto='_auto' if not self.vr else ''
            )
        result = self.session.get(url, headers=self.headers, cookies=self.cookies)
        m3u8_doc = result.content.decode("utf-8")
        psch, pkey, pdkey = StripChat._getMouflonFromM3U(m3u8_doc)
        if pdkey is None:
            self.log(f'Failed to get mouflon decryption key')
            return []
        variants, _ = super().getPlaylistVariants(m3u_data=m3u8_doc)
        return [variant | {'url': f'{variant["url"]}{"&" if "?" in variant["url"] else "?"}psch={psch}&pkey={pkey}'}
                for variant in variants]

    @staticmethod
    def uniq(length=16):
        chars = ''.join(chr(i) for i in range(ord('a'), ord('z')+1))
        chars += ''.join(chr(i) for i in range(ord('0'), ord('9')+1))
        return ''.join(random.choice(chars) for _ in range(length))

    def _getStatusData(self, username):
        r = self.session.get(
            f'https://stripchat.com/api/front/v2/models/username/{username}/cam?uniq={StripChat.uniq()}',
            headers=self.headers
        )

        try:
            data = r.json()
        except requests.exceptions.JSONDecodeError:
            self.log('Failed to parse JSON response')
            return None
        return data

    def _update_lastInfo(self, data):
        if data is None:
            return None
        if 'cam' not in data:
            if 'error' in data:
                error = data['error']
                if error == 'Not Found':
                    return Status.NOTEXIST
                self.logger.warn(f'Status returned error: {error}')
            return Status.UNKNOWN

        self.lastInfo = {'model': data['user']['user']}
        if isinstance(data['cam'], dict):
            self.lastInfo |= data['cam']
        return None

    @classmethod
    def _fetchModelsList(cls, model_ids):
        # --- models/list 418 fix (2026-09-23) ---
        # The per-username /cam API is Cloudflare bot-blocked (HTTP 418).
        # models/list is a sibling endpoint that is NOT blocked and is bulk-capable.
        base_url = 'https://stripchat.com/api/front/models/list?'
        batch_num = 100
        data_map = {}
        id_list = [str(m) for m in model_ids]
        for _batch in [id_list[i:i + batch_num] for i in range(0, len(id_list), batch_num)]:
            session = requests.Session()
            session.headers.update(cls.headers)
            try:
                r = session.get(base_url + '&'.join('modelIds[]=' + mid for mid in _batch), timeout=10)
                data = r.json()
            except (requests.exceptions.JSONDecodeError, ValueError, requests.exceptions.RequestException):
                print('[SC] Failed to parse JSON response from models/list')
                return {}
            data_map |= {str(model['id']): model for model in data.get('models', [])}
        return data_map

    def getRoomIdFromUsername(self, username):
        if username == self.username and self.room_id is not None:
            return self.room_id
        try:
            r = requests.get('https://hu.stripchat.com/api/front/users/user-ids/' + username,
                             headers=self.headers, timeout=10)
            data = r.json()
            _id = str(data['id']) if data.get('id') else None
        except requests.exceptions.JSONDecodeError:
            self.log('Failed to parse JSON response')
            return None
        except (KeyError, TypeError, requests.exceptions.RequestException):
            self.log('No user ID found')
            return None
        return _id

    def _applyModelData(self, model_data):
        if model_data.get('gender'):
            self.gender = StripChat._GENDER_MAP.get(model_data.get('gender'))
        if model_data.get('country'):
            self.country = model_data.get('country', '').upper()
        elif model_data.get('languages'):
            for lang in model_data['languages']:
                if lang.upper() in COUNTRIES:
                    self.country = lang.upper()
                    break
        self.lastInfo = {'model': model_data}
        status = model_data.get('status')
        if status == "public" and (model_data.get('isOnline') or model_data.get('isLive')):
            return Status.PUBLIC
        if status in self._PRIVATE_STATUSES:
            return Status.PRIVATE
        if status in self._OFFLINE_STATUSES:
            return Status.OFFLINE
        self.logger.warn('Got unknown status: ' + str(status))
        return Status.UNKNOWN

    def getStatus(self):
        if not self.room_id:
            self.room_id = self.getRoomIdFromUsername(self.username)
            if not self.room_id:
                return Status.NOTEXIST
        data_map = StripChat._fetchModelsList([self.room_id])
        model_data = data_map.get(str(self.room_id))
        if not model_data:
            return Status.NOTEXIST
        model_username = model_data.get('username')
        if model_data.get('previousUsername') == self.username and model_username and model_username != self.username:
            self.logger.info('Model name changed, new name: ' + model_username)
            _old_dir = self.outputFolder
            self.setUsername(model_username)
            _new_dir = self.outputFolder
            try:
                if os.path.exists(_old_dir) and not os.path.exists(_new_dir):
                    os.rename(_old_dir, _new_dir)
            except Exception as _e:
                self.logger.warning('Could not rename output folder: ' + str(_e))
        return self._applyModelData(model_data)

    @classmethod
    def getStatusBulk(cls, streamers):
        model_ids = {}
        for streamer in streamers:
            if not isinstance(streamer, StripChat):
                continue
            if streamer.room_id:
                model_ids[str(streamer.room_id)] = streamer

        base_url = 'https://stripchat.com/api/front/models/list?'
        batch_num = 100
        data_map = {}
        model_id_list = list(model_ids)
        for _batch_ids in [model_id_list[i:i+batch_num] for i in range(0, len(model_id_list), batch_num)]:
            session = requests.Session()
            session.headers.update(cls.headers)
            r = session.get(base_url + '&'.join(f'modelIds[]={model_id}' for model_id in _batch_ids), timeout=10)

            try:
                data = r.json()
            except requests.exceptions.JSONDecodeError:
                print('Failed to parse JSON response')
                return
            data_map |= {str(model['id']): model for model in data.get('models', [])}

        for model_id, streamer in model_ids.items():
            model_data = data_map.get(str(model_id))
            if not model_data:
                continue  # missing id = renamed/deleted/transient; leave status untouched
            if model_data.get('gender'):
                streamer.gender = cls._GENDER_MAP.get(model_data.get('gender'))
            if model_data.get('country'):
                streamer.country = model_data.get('country', '').upper()
            status = model_data.get('status')
            if status == "public" and (model_data.get("isOnline") or model_data.get("isLive")):
                streamer.setStatus(Status.PUBLIC)
            elif status in cls._PRIVATE_STATUSES:
                streamer.setStatus(Status.PRIVATE)
            elif status in cls._OFFLINE_STATUSES:
                streamer.setStatus(Status.OFFLINE)
            else:
                print(f'[{streamer.siteslug}] {streamer.username}: Bulk update got unknown status: {status}')
                streamer.setStatus(Status.UNKNOWN)

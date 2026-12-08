"""Klucze deszyfrujące StripChata: poziom z playlisty i moduł odtwarzacza.

Klucze rotują razem z wersją modułu odtwarzacza (MMP). Moduł jest
ładowany z zewnętrznego origin, a jego adres i sposób wskazywania
wersji zmieniły się dwa razy — dlatego kod szukał ich w miejscu, które
już nie istnieje i nic nie znalazł.
"""
import base64
import os
import re
import sys

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_ROOT)

from streamonitor.sites.stripchat import StripChat  # noqa: E402


# --- the key from the playlist ---------------------------------------------

def test_the_key_is_taken_from_the_tag_of_the_playlist():
    """The tag carries the key of the session after the public one."""
    tag = ['#EXT-X-MOUFLON', 'FILE', 'scheme', 'publickey1234567', 'decryptionkey123']
    assert StripChat._pdkeyFromTag(tag, 'publickey1234567') == 'decryptionkey123'


def test_the_tag_without_a_key_gives_nothing():
    tag = ['#EXT-X-MOUFLON', 'FILE', 'scheme', 'publickey1234567']
    assert StripChat._pdkeyFromTag(tag, 'publickey1234567') is None


def test_the_public_key_is_not_taken_as_the_private_one():
    tag = ['#EXT-X-MOUFLON', 'FILE', 'scheme', 'publickey1234567', 'publickey1234567']
    assert StripChat._pdkeyFromTag(tag, 'publickey1234567') is None


def test_the_parameters_of_the_request_are_not_mistaken_for_a_key():
    """The parameters after the key are longer and carry characters."""
    tag = ['#EXT-X-MOUFLON', 'FILE', 'scheme', 'publickey1234567', 'publickey=1&other=2']
    assert StripChat._pdkeyFromTag(tag, 'publickey1234567') is None


def test_a_key_that_is_not_alphanumeric_is_skipped():
    tag = ['#EXT-X-MOUFLON', 'FILE', 'scheme', 'publickey1234567', 'not-a-key-!!', 'decryptionkey123']
    assert StripChat._pdkeyFromTag(tag, 'publickey1234567') == 'decryptionkey123'


# --- the module of the player ----------------------------------------------

def test_the_table_of_the_module_is_found():
    module = ('function Tr(){var e=["wvr","ybMu"];return e}'
              'function Rr(e,t){e-=254;var r=Tr();return r[e]}')
    assert StripChat._mouflonStringTable(module) == ['wvr', 'ybMu']


def test_the_strings_of_the_module_are_decoded():
    """The alphabet of the module starts with the lower case letters."""
    value = base64.b64encode(b'prototype').decode()
    shifted = value.translate(str.maketrans(
        'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=',
        'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/='))
    assert StripChat._decodeMouflonString(shifted) == 'prototype'


def test_a_string_without_the_padding_is_decoded():
    """The module builds the string without the padding."""
    value = base64.b64encode(b'timeout').decode().rstrip('=')
    shifted = value.translate(str.maketrans(
        'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=',
        'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/='))
    assert StripChat._decodeMouflonString(shifted) == 'timeout'


def test_a_broken_string_gives_nothing():
    assert StripChat._decodeMouflonString('!!!!') == ''


# --- the cache -------------------------------------------------------------

def test_the_key_is_cached_in_the_local_file(client, tmp_path, monkeypatch):
    """The key of a session is remembered, so the file grows on its own."""
    path = tmp_path / 'keys.json'
    monkeypatch.setattr(StripChat, '_mouflon_cache_filename', str(path))
    monkeypatch.setattr(StripChat, '_mouflon_keys', {})

    StripChat._cacheMouflonKey('publickey1234567', 'decryptionkey123')
    assert path.exists()
    import json
    assert json.loads(path.read_text()) == {'publickey1234567': 'decryptionkey123'}

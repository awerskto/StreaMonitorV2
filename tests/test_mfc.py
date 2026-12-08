"""Testy pobierania z MyFreeCams.

Strona share.myfreecams.com pokazuje dane podgladu (serwer, id modelki)
tylko odwiedzajacym, ktorzy przyjeli zgode 18+. Bez ciasteczka `gw` kazda
modelka wyglada na offline. Sam strumien jest teraz LL-HLS (CMAF) z
osobna grupa audio z edgevideo.myfreecams.com; stare adresy
previews.myfreecams.com/..._previewurl zwracaja 404.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from streamonitor.sites.myfreecams import MyFreeCams


class _Response:
    status_code = 200


def test_the_age_cookie_is_set():
    """Bez ciasteczka gw strona nie ma sekcji campreview."""
    bot = MyFreeCams('somechannel')
    cookies = {c.name: c for c in bot.session.cookies}
    assert 'gw' in cookies
    assert cookies['gw'].value == 'true'
    assert cookies['gw'].domain == '.myfreecams.com'


def test_the_playlist_is_the_llhls_one(monkeypatch):
    """Adres strumienia to playlist_cmaf.m3u8 z edgevideo."""
    bot = MyFreeCams('somechannel')
    bot.attrs = {
        'data-cam-preview-model-id-value': '47299462',
        'data-cam-preview-server-id-value': '1161',
        'data-cam-preview-is-wzobs-value': 'true',
    }
    asked = []
    monkeypatch.setattr(bot.session, 'get',
                        lambda url, *a, **k: asked.append(url) or _Response())
    monkeypatch.setattr(bot, 'getWantedResolutionPlaylist',
                        lambda url: 'local-master')

    assert bot.getVideoUrl(refresh=True) == 'local-master'
    assert asked == [
        'https://edgevideo.myfreecams.com/llhls/NxServer/1161/'
        'ngrp:mfc_a_147299462.f4v_cmaf/playlist_cmaf.m3u8'
    ]


def test_without_wzobs_there_is_no_prefix(monkeypatch):
    """Modelki bez wzobs maja adres bez a_."""
    bot = MyFreeCams('somechannel')
    bot.attrs = {
        'data-cam-preview-model-id-value': '1234',
        'data-cam-preview-server-id-value': '77',
        'data-cam-preview-is-wzobs-value': 'false',
    }
    asked = []
    monkeypatch.setattr(bot.session, 'get',
                        lambda url, *a, **k: asked.append(url) or _Response())
    monkeypatch.setattr(bot, 'getWantedResolutionPlaylist',
                        lambda url: 'local-master')

    bot.getVideoUrl(refresh=True)
    assert asked == [
        'https://edgevideo.myfreecams.com/llhls/NxServer/77/'
        'ngrp:mfc_100001234.f4v_cmaf/playlist_cmaf.m3u8'
    ]

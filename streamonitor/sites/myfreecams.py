import urllib.parse
import requests
from bs4 import BeautifulSoup
from streamonitor.bot import Bot
from streamonitor.enums import Status


class MyFreeCams(Bot):
    site = 'MyFreeCams'
    siteslug = 'MFC'

    def __init__(self, username):
        super().__init__(username)
        self.attrs = {}
        self.videoUrl = None
        # share.myfreecams.com includes the campreview markup only for
        # visitors that accepted the 18+ prompt. Without the cookie the
        # page is a plain profile with an age gate, so every channel would
        # look offline. The server only checks that 'gw' is present.
        self.session.cookies.set('gw', 'true', domain='.myfreecams.com')

    def getWebsiteURL(self):
        return "https://www.myfreecams.com/#" + self.username

    def getVideoUrl(self, refresh=False):
        if not refresh:
            return self.videoUrl

        if 'data-cam-preview-model-id-value' not in self.attrs:
            return None

        sid = self.attrs['data-cam-preview-server-id-value']
        mid = 100000000 + int(self.attrs['data-cam-preview-model-id-value'])
        a = 'a_' if self.attrs['data-cam-preview-is-wzobs-value'] == 'true' else ''
        # The previews.myfreecams.com/f4v_mobile_..._previewurl addresses are
        # gone: the stream is served as LL-HLS with a separate audio group
        # from edgevideo.myfreecams.com.
        playlist_url = (f"https://edgevideo.myfreecams.com/llhls/NxServer/{sid}/"
                        f"ngrp:mfc_{a}{mid}.f4v_cmaf/playlist_cmaf.m3u8")
        r = self.session.get(playlist_url)
        if r.status_code != 200:
            return None
        return self.getWantedResolutionPlaylist(playlist_url)

    def getStatus(self):
        r = self.session.get(f'https://share.myfreecams.com/{self.username}')
        if r.status_code == 404:
            return Status.NOTEXIST
        if r.status_code != 200:
            return Status.UNKNOWN
        doc = r.content
        startpos = doc.find(b'https://www.myfreecams.com/php/tracking.php?')
        endpos = doc.find(b'"', startpos)
        url = urllib.parse.urlparse(doc[startpos:endpos])
        qs = urllib.parse.parse_qs(url.query)
        if b'model_id' not in qs:
            return Status.NOTEXIST

        doc = BeautifulSoup(doc, 'html.parser')
        params = doc.find(class_='campreview')
        if params:
            self.attrs = params.attrs
            self.videoUrl = self.getVideoUrl(refresh=True)
            if self.videoUrl:
                return Status.PUBLIC
            else:
                return Status.PRIVATE
        else:
            return Status.OFFLINE

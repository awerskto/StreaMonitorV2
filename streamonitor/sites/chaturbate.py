import re
import requests
from streamonitor.bot import Bot
from streamonitor.enums import Status, Gender
from parameters import CB_LOCAL_RENDITIONS


class Chaturbate(Bot):
    site = 'Chaturbate'
    siteslug = 'CB'
    bulk_update = True
    # Chaturbate splits the stream into renditions and ffmpeg starts every
    # one of them at its own live edge. Their chunklists are numbered
    # independently, so the picture would start about a second after the
    # sound and the recording would begin with a frozen picture.
    _local_rendition_playlists = CB_LOCAL_RENDITIONS

    _GENDER_MAP = {
        'f': Gender.FEMALE,
        'm': Gender.MALE,
        's': Gender.TRANS,
        'c': Gender.BOTH,
    }

    def __init__(self, username):
        super().__init__(username)
        # True when the last request for the stream url failed, so the url
        # in `lastInfo` is the old one with a token that is running out.
        self.stale_url = False
        self.sleep_on_offline = 30
        self.sleep_on_error = 60
    
    def getWebsiteURL(self):
        return "https://www.chaturbate.com/" + self.username
    
    def getVideoUrl(self):
        if self.bulk_update:
            self.getStatus()
        url = self.lastInfo['url']
        if not url:
            return None
        if self.lastInfo.get('cmaf_edge'):
            url = url.replace('playlist.m3u8', 'playlist_sfm4s.m3u8')
            url = re.sub('live-.+amlst', 'live-c-fhls/amlst', url)

        # Keep the master playlist fresh while the recording runs. Chaturbate
        # embeds a short lived session token in the chunklist URLs; once it
        # expires the segment requests fail with HTTP 403 and the audio and
        # video renditions stall independently, which desynchronises them.
        self.playlist_refresher = self._makePlaylistRefresher(url)
        if self._local_rendition_playlists:
            self.rendition_refresher = self.refreshRenditionPlaylists

        return self.getWantedResolutionPlaylist(url)

    def getFreshVideoUrl(self):
        """The url of the stream with a fresh session token.

        The token of a session dies after about two minutes. A recording
        that was started with an old url dies with it, so a new url has to
        be asked for before the next recording starts. The old url is only
        used when the request for a new one fails.
        """
        try:
            status = self.getStatus()
        except Exception:
            status = Status.RATELIMIT
        if status == Status.RATELIMIT:
            # The request failed. The url of the last successful request is
            # still the best one available, even though its token is
            # running out.
            self.stale_url = True
            return None
        self.stale_url = False
        url = self.lastInfo.get('url')
        if not url:
            return None
        if self.lastInfo.get('cmaf_edge'):
            url = url.replace('playlist.m3u8', 'playlist_sfm4s.m3u8')
            url = re.sub('live-.+amlst', 'live-c-fhls/amlst', url)
        self.playlist_refresher = self._makePlaylistRefresher(url)
        if self._local_rendition_playlists:
            self.rendition_refresher = self.refreshRenditionPlaylists
        return self.getWantedResolutionPlaylist(url)
    def _makePlaylistRefresher(self, master_url):
        """Return a callable that rewrites the local master playlist with a
        fresh session token.

        The token of a session dies after about two minutes. The refresher
        asks for a new url every `PLAYLIST_REFRESH_INTERVAL` seconds and
        writes it to the playlist that ffmpeg reads. When the request
        fails, the playlist keeps the url it has: rewriting it with the
        same url would only throw the token of that url away earlier.
        """
        state = {'url': master_url}

        def refresh():
            try:
                status = self.getStatus()
            except Exception:
                return
            if status == Status.RATELIMIT:
                # The request failed, `lastInfo` still holds the old url.
                # Its token is running out, but writing it again would not
                # make it any fresher.
                return
            new_url = self.lastInfo.get('url')
            if not new_url:
                return
            state['url'] = new_url
            try:
                self.getWantedResolutionPlaylist(new_url)
            except Exception:
                pass

        return refresh
    
    @staticmethod
    def _parseStatus(status):
        if status == "public":
            return Status.PUBLIC
        elif status in ["private", "hidden"]:
            return Status.PRIVATE
        else:
            return Status.OFFLINE

    def getStatus(self):
        headers = {"X-Requested-With": "XMLHttpRequest"}
        data = {"room_slug": self.username, "bandwidth": "high"}

        try:
            r = self.session.post("https://chaturbate.com/get_edge_hls_url_ajax/", headers=headers, data=data, timeout=15)
            self.lastInfo = r.json()
            status = self._parseStatus(self.lastInfo['room_status'])
            if status == status.PUBLIC and not self.lastInfo['url']:
                status = status.RESTRICTED
        except:
            # The request failed. `lastInfo` keeps the url of the last
            # successful request, but its session token is running out. The
            # caller has to know that the url is stale, so the flag is set
            # and the playlist is not rewritten with it.
            self.stale_url = True
            status = Status.RATELIMIT

        self.ratelimit = status == Status.RATELIMIT
        return status

    @classmethod
    def getStatusBulk(cls, streamers):
        for streamer in streamers:
            if not isinstance(streamer, Chaturbate):
                continue

        session = requests.Session()
        session.headers.update(cls.headers)
        r = session.get("https://chaturbate.com/affiliates/api/onlinerooms/?format=json&wm=DkfRj", timeout=10)

        try:
            data = r.json()
        except requests.exceptions.JSONDecodeError:
            print('Failed to parse JSON response')
            return
        data_map = {str(model['username']).lower(): model for model in data}

        for streamer in streamers:
            # A proxied channel is invisible in the local room list: the
            # region of this server decides what is listed. Its own status
            # check goes through the proxy and knows better.
            if getattr(streamer, 'proxy', None):
                continue
            model_data = data_map.get(streamer.username.lower())
            if not model_data:
                streamer.setStatus(Status.OFFLINE)
                continue
            if model_data.get('gender'):
                streamer.gender = cls._GENDER_MAP.get(model_data.get('gender'))
            if model_data.get('country'):
                streamer.country = model_data.get('country', '').upper()
            status = cls._parseStatus(model_data['current_show'])
            if status == status.PUBLIC:
                if streamer.sc in [status.PUBLIC, Status.RESTRICTED]:
                    continue
                status = streamer.getStatus()
            if status == Status.UNKNOWN:
                print(f'[{streamer.siteslug}] {streamer.username}: Bulk update got unknown status: {status}')
            streamer.setStatus(status)

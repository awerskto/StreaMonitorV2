from __future__ import unicode_literals
import os
import re
import traceback
from enum import Enum
import tempfile
from urllib.parse import urljoin

import m3u8
import time
from time import sleep
from datetime import datetime
from threading import Thread

import requests
import requests.cookies

from streamonitor.enums import Status, COUNTRIES, Gender, GENDER_DATA
from streamonitor.utils.proxy_config import get_proxy, get_proxy_list, next_proxy
import streamonitor.log as log
from parameters import DOWNLOADS_DIR, DEBUG, WANTED_RESOLUTION, WANTED_RESOLUTION_PREFERENCE, CONTAINER, HTTP_USER_AGENT
from streamonitor.downloaders.ffmpeg import getVideoFfmpeg
from streamonitor.disk_budget import budget_exceeded, space_good
from streamonitor.models import VideoData

LOADED_SITES = set()


class Bot(Thread):
    site = None
    siteslug = None
    aliases = []
    ratelimit = False
    bulk_update = False

    sleep_on_private = 5
    sleep_on_offline = 5
    sleep_on_long_offline = 300
    sleep_on_error = 20
    sleep_on_ratelimit = 180
    long_offline_timeout = 600

    headers = {
        "User-Agent": HTTP_USER_AGENT
    }

    status_messages = {
        Status.UNKNOWN: "Unknown error",
        Status.PUBLIC: "Channel online",
        Status.OFFLINE: "No stream",
        Status.LONG_OFFLINE: "No stream for a while",
        Status.PRIVATE: "Private show",
        Status.RATELIMIT: "Rate limited",
        Status.NOTEXIST: "Nonexistent user",
        Status.NOTRUNNING: "Not running",
        Status.ERROR: "Error on downloading",
        Status.RESTRICTED: "Model is restricted, maybe geo-block"
    }

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)

        if cls.site:
            global LOADED_SITES
            LOADED_SITES.add(cls)

    def __init__(self, username):
        super().__init__()
        self.username = username
        self.logger = self.getLogger()

        self.session = requests.Session()
        self.session.headers.update(self.headers)

        # A channel that blocks the region of this server is recorded through
        # a proxy from proxies.json. The list carries the failover: when one
        # server dies, the next one is tried.
        self.proxy = get_proxy(username, self.site, self.siteslug)
        self.proxy_pool = get_proxy_list(username, self.site, self.siteslug)
        if self.proxy:
            self.session.proxies = {'http': self.proxy, 'https': self.proxy}
            self.logger.info(f'Using proxy {self.proxy} for {username}')

        self.cookies = None
        self.cookieUpdater = None
        self.cookie_update_interval = 0

        self.lastInfo = {}  # This dict will hold information about stream after getStatus is called. One can use this in getVideoUrl
        self.running = False
        self.quitting = False
        self.sc: Status = Status.NOTRUNNING  # Status code
        self.previous_status = None
        self.getVideo = getVideoFfmpeg
        self.stopDownload = None
        # Optional callable that refreshes the local master playlist while a
        # recording is running (see the ffmpeg downloader). Sites that embed
        # a short lived session token in their playlist URLs should set it.
        self.playlist_refresher = None
        self.recording = False
        # When the current recording started, for the notification panel.
        self.recording_started_at = 0
        self.video_files = []
        self.video_files_total_size = 0
        self.cache_file_list()

        self.gender = None
        self.country = None
        self.url = self.getWebsiteURL()

    def setUsername(self, username):
        self.username = username
        self.logger = self.getLogger()
        self.cache_file_list()
        self.url = self.getWebsiteURL()

    def getLogger(self):
        if hasattr(self, 'logger') and self.logger:
            self.logger.removeHandler(self.logger.handlers[0])
        return log.Logger("[" + self.siteslug + "] " + self.username).get_logger()

    def restart(self):
        self.running = True

    def stop(self, a, b, thread_too=False):
        if self.running:
            self.log("Stopping...")
            if self.stopDownload:
                self.stopDownload()
            self.running = False
        if thread_too:
            self.quitting = True

    def getStatus(self):
        return Status.UNKNOWN

    def log(self, message):
        self.logger.info(message)

    def debug(self, message, filename=None):
        if DEBUG:
            self.logger.debug(message)
            if not filename:
                filename = os.path.join(self.outputFolder, 'debug.log')
            with open(filename, 'a+') as debugfile:
                debugfile.write(message + '\n')

    def status(self):
        message = self.status_messages.get(self.sc) or self.status_messages.get(Status.UNKNOWN)
        if self.sc == Status.NOTEXIST:
            self.running = False
        return message

    def getWebsiteURL(self):
        return "javascript:void(0)"

    @property
    def country_data(self):
        return COUNTRIES.get(self.country, {'flag': '', 'name': 'Unknown'})

    @property
    def gender_data(self):
        return GENDER_DATA.get(self.gender, GENDER_DATA.get(Gender.UNKNOWN))

    def cache_file_list(self):
        videos_folder = self.outputFolder
        _videos = []
        _total_size = 0
        if os.path.isdir(videos_folder):
            try:
                for file in os.scandir(videos_folder):
                    if file.is_dir():
                        continue
                    if not os.path.splitext(file.name)[1][1:] in ['mp4', 'mkv', 'webm', 'mov', 'avi', 'wmv', 'ts']:
                        continue
                    video = VideoData(file, self.username)
                    _total_size += video.filesize
                    _videos.append(video)
            except Exception as e:
                self.logger.warning(e)
        self.video_files = _videos
        self.video_files_total_size = _total_size

    def _queue_media_pipeline(self):
        """Hand the finished recordings to the media pipeline.

        Runs in the background: the Bot thread must never wait for thumbnails.
        The import is local because the httpmanager package imports this
        module, so a top level import would be circular.
        """
        try:
            from streamonitor.managers.httpmanager import media_manager
            media_manager.enqueue(self.outputFolder, self.username, self.siteslug, self.logger)
        except Exception as e:
            self.logger.warning(f"Could not queue media pipeline: {e}")

    def _notify_live(self):
        """Tell the user that the channel went live."""
        try:
            from streamonitor import notifications
            notifications.notify_live(self)
        except Exception as e:
            self.logger.warning(f"Could not send the notification: {e}")

    def _notify_recording_ended(self):
        """Tell the user that the recording of the channel ended."""
        try:
            from streamonitor import notifications
            notifications.notify_recording_ended(self)
        except Exception as e:
            self.logger.warning(f"Could not send the notification: {e}")

    def _sleep(self, time):
        while time > 0:
            sleep(1)
            time -= 1
            if self.quitting or not self.running:
                return

    def advance_proxy(self):
        """Switch to the next server of the list after a failed attempt.

        Returns the new proxy, or None when the list is exhausted; the
        channel then keeps the last server.
        """
        following = next_proxy(self.username, self.site, self.siteslug,
                               failed=self.proxy)
        if not following:
            return None
        self.proxy = following
        self.session.proxies = {'http': self.proxy, 'https': self.proxy}
        self.logger.info(f'[{self.siteslug}] {self.username}: '
                         f'failover to {self.proxy}')
        return self.proxy

    def run(self):
        while not self.quitting:
            while not self.running and not self.quitting:
                sleep(1)
            if self.quitting:
                break

            offline_time = self.long_offline_timeout + 1  # Don't start polling when streamer was offline at start
            while self.running:
                try:
                    self.recording = False
                    if not self.bulk_update or self.sc == Status.NOTRUNNING:
                        try:
                            self.sc = self.getStatus()
                        except Exception as e:
                            self.logger.exception(e)
                            self.sc = Status.ERROR
                    # Check if the status has changed and log the update if it's different from the previous status
                    if self.sc != self.previous_status:
                        self.log(self.status())
                        self.previous_status = self.sc
                    # A dead proxy shows up as a rate limit or an error: the
                    # site answers nothing through it. The next server of the
                    # list is tried before anything waits out a limit.
                    if self.proxy_pool and self.sc in (Status.RATELIMIT, Status.ERROR):
                        if self.advance_proxy():
                            # NotRunning makes the next iteration call the
                            # status through the new server; without it the
                            # rotation would spin without a fresh attempt.
                            self.sc = Status.NOTRUNNING
                            continue
                    if self.sc == Status.ERROR:
                        self._sleep(self.sleep_on_error)
                    if self.sc == Status.OFFLINE:
                        offline_time += self.sleep_on_offline
                        if offline_time > self.long_offline_timeout:
                            self.sc = Status.LONG_OFFLINE
                    elif self.sc == Status.PUBLIC or self.sc == Status.PRIVATE:
                        offline_time = 0
                        if self.sc == Status.PUBLIC:
                            if self.cookie_update_interval > 0 and self.cookieUpdater is not None:
                                def update_cookie():
                                    while self.sc == Status.PUBLIC and not self.quitting and self.running:
                                        self._sleep(self.cookie_update_interval)
                                        ret2 = self.cookieUpdater()
                                        if ret2:
                                            self.debug('Updated cookies')
                                        else:
                                            self.logger.warning('Failed to update cookies')
                                cookie_update_process = Thread(target=update_cookie)
                                cookie_update_process.start()

                            # The recordings may not use more space than the
                            # budget allows. Without this check the session
                            # fills the disk before the detector, which runs
                            # every 5 seconds, gets to it.
                            if budget_exceeded():
                                self.logger.warning(
                                    'Disk budget used up, recording not started')
                                self._sleep(self.sleep_on_error)
                                continue
                            if not space_good():
                                self.logger.warning(
                                    'Not enough free space, recording not started')
                                self._sleep(self.sleep_on_error)
                                continue
                            try:
                                # A channel with a session token needs a
                                # fresh url for every recording: the token of
                                # the previous one dies after two minutes.
                                if hasattr(self, 'getFreshVideoUrl'):
                                    video_url = self.getFreshVideoUrl()
                                else:
                                    video_url = self.getVideoUrl()
                            except Exception as e:
                                self.logger.exception(e)
                                self.logger.error('Failed to get video url')
                                video_url = None
                            if video_url is None:
                                self.sc = Status.ERROR
                                self.logger.error(self.status())
                                # The proxy may have died: a dead server also
                                # makes the url fetch fail. Only a channel
                                # with a list rotates.
                                if self.proxy_pool and self.advance_proxy():
                                    continue
                                self._sleep(self.sleep_on_error)
                                continue
                            self.log('Started downloading show')
                            self.recording = True
                            self.recording_started_at = time.time()
                            self._notify_live()
                            file = self.genOutFilename()
                            try:
                                ret = self.getVideo(self, video_url, file)
                            except Exception as e:
                                self.logger.exception(e)
                                ret = False
                            self.recording = False
                            if not ret:
                                self.log('Recording ended with error')
                                # The file may still be complete, so let the media
                                # pipeline look at the folder either way.
                                self._queue_media_pipeline()
                                self.sc = Status.ERROR
                                self.log(self.status())
                                # The server may have died mid stream: the next
                                # one of the list is tried right away.
                                if self.proxy_pool and self.advance_proxy():
                                    continue
                                self._sleep(self.sleep_on_error)
                                continue
                            self.log('Recording ended')
                            self._queue_media_pipeline()
                            self._notify_recording_ended()
                            try:
                                self.cache_file_list()
                            except Exception as e:
                                self.logger.exception(e)
                except Exception as e:
                    self.logger.exception(e)
                    try:
                        self.cache_file_list()
                    except Exception as e:
                        self.logger.exception(e)
                    self.log(self.status())
                    self.recording = False
                    self._sleep(self.sleep_on_error)
                    continue

                if self.quitting:
                    break
                elif self.bulk_update:
                    self._sleep(1)
                elif self.ratelimit:
                    # A dead proxy shows up here too: the status request fails
                    # and the site answers nothing. The next server of the
                    # list is tried instead of waiting out the rate limit.
                    if self.proxy_pool and self.advance_proxy():
                        continue
                    self._sleep(self.sleep_on_ratelimit)
                elif offline_time > self.long_offline_timeout:
                    self._sleep(self.sleep_on_long_offline)
                elif self.sc == Status.PRIVATE:
                    self._sleep(self.sleep_on_private)
                else:
                    self._sleep(self.sleep_on_offline)

            self.sc = Status.NOTRUNNING
            self.log("Stopped")

    def setStatus(self, sc):
        if self.sc == Status.LONG_OFFLINE and sc == Status.OFFLINE:
            return
        self.sc = sc

    def getPlaylistVariants(self, url=None, m3u_data=None):
        sources = []

        if isinstance(m3u_data, m3u8.M3U8):
            variant_m3u8 = m3u_data
        elif isinstance(m3u_data, str):
            variant_m3u8 = m3u8.loads(m3u_data)
        elif not m3u_data or url:
            result = self.session.get(url, headers=self.headers, cookies=self.cookies)
            m3u8_doc = result.content.decode("utf-8")
            variant_m3u8 = m3u8.loads(m3u8_doc)
        else:
            return sources

        for playlist in variant_m3u8.playlists:
            stream_info = playlist.stream_info
            resolution = stream_info.resolution if type(stream_info.resolution) is tuple else (0, 0)
            sources.append({
                'url': playlist.uri,
                'resolution': resolution,
                'frame_rate': stream_info.frame_rate,
                'bandwidth': stream_info.bandwidth
            })

        if not variant_m3u8.is_variant and len(sources) >= 1:
            self.logger.warn("Not variant playlist, can't select resolution")
            return None
        return sources, variant_m3u8  # ([(url, (width, height)),...], m3u8.M3U8)

    def constructMasterPlaylist(self, master_url, wanted_url, variant_m3u8,
                                wanted_audio_group=None):
        """Build a local master playlist for ffmpeg.

        ffmpeg's HLS demuxer opens EVERY rendition advertised in the master
        playlist, even the ones the selected variant does not use. Chaturbate
        advertises three audio renditions (aac_96/128/192) that are all marked
        DEFAULT=YES, so ffmpeg would open all three, reload all three on every
        playlist refresh and re-download each init section - which triggers the
        "duplicated MOOV atom" bug and makes the audio and video renditions
        drift apart.

        Keeping only the rendition that the selected variant actually declares
        avoids that entirely.
        """
        # Keep only the selected video variant, rewrite its URI to absolute
        playlists = variant_m3u8.playlists.copy()
        for playlist in playlists:
            variant_m3u8.playlists.remove(playlist)
            if playlist.uri == wanted_url:
                playlist.uri = urljoin(master_url, wanted_url)
                variant_m3u8.playlists.append(playlist)

        # Rewrite audio (and other) media URIs to absolute
        for media in variant_m3u8.media:
            media.uri = urljoin(master_url, media.uri)

        # Drop the audio renditions the selected variant does not reference.
        # Keep the MediaList type: dumps() renders it with str(), and a plain
        # list would be serialised as a Python repr.
        if wanted_audio_group:
            kept_media = [media for media in variant_m3u8.media
                          if media.group_id == wanted_audio_group]
            variant_m3u8.media = type(variant_m3u8.media)(kept_media)

        # Some sites split the stream into renditions that ffmpeg has to
        # start separately. Their chunklists are served from local files, so
        # both renditions begin at the same moment of the stream.
        if getattr(self, '_local_rendition_playlists', False):
            self._localiseRenditions(master_url, variant_m3u8, wanted_url,
                                     wanted_audio_group)

        playlist_path = os.path.join(self.outputFolder, ".playlist.m3u8")
        os.makedirs(self.outputFolder, exist_ok=True)
        # Write atomically: ffmpeg re-reads this file while recording, and a
        # half-written playlist would make it fail to parse the master.
        tmp_path = playlist_path + ".tmp"
        variant_m3u8.dump(tmp_path)
        os.replace(tmp_path, playlist_path)
        return playlist_path

    def _localiseRenditions(self, master_url, variant_m3u8, wanted_url,
                             wanted_audio_group):
        """Serve the chunklists of the renditions from local files.

        ffmpeg starts every rendition of a master playlist at its own live
        edge. The chunklists of the picture and of the sound are numbered
        independently, so "the same segment" means a different moment in
        each of them: the picture starts about a second later than the
        sound, and the recording begins with a frozen picture.

        Both chunklists are fetched at the same moment here, so both
        renditions start at the same point of the stream and the recording
        begins with sound and picture together.
        """
        playlists = variant_m3u8.playlists
        variant = next((p for p in playlists
                        if p.uri in (wanted_url, urljoin(master_url, wanted_url))),
                       None)
        if variant is None:
            return False
        media = None
        if wanted_audio_group:
            media = next((m for m in variant_m3u8.media
                          if m.group_id == wanted_audio_group), None)
        if media is None:
            return False

        video_url = urljoin(master_url, variant.uri)
        audio_url = urljoin(master_url, media.uri)
        texts = self._fetchRenditionPlaylists(video_url, audio_url)
        if texts is None:
            return False

        work_dir = self._renditionWorkDir()
        video_path = os.path.join(work_dir, "playlist-video.m3u8")
        audio_path = os.path.join(work_dir, "playlist-audio.m3u8")
        try:
            self._writeRenditionPlaylist(video_path, texts[0], master_url)
            self._writeRenditionPlaylist(audio_path, texts[1], master_url)
        except OSError as e:
            self.logger.warning(f"Could not write the rendition playlists: {e}")
            return False

        # The addresses are kept, so the playlists can be refreshed while
        # the recording runs. ffmpeg reads them from the local files.
        self._rendition_playlist_urls = (video_url, audio_url)
        self._rendition_playlist_paths = (video_path, audio_path)
        variant.uri = f'file://{video_path}'
        media.uri = f'file://{audio_path}'
        return True

    def _renditionWorkDir(self):
        """Directory of the local chunklists of the renditions.

        The uri of a local file inside a playlist has to be free of spaces
        and brackets, and ffmpeg does not decode the escaped ones. The
        recording folder is named after the channel ("name [CB]"), so the
        playlists live in a plain directory of their own.
        """
        work_dir = os.path.join(tempfile.gettempdir(),
                                'streamonitor-' + re.sub(r'[^A-Za-z0-9_.-]', '_',
                                                        f'{self.siteslug}-{self.username}'))
        os.makedirs(work_dir, exist_ok=True)
        return work_dir

    def _fetchRenditionPlaylists(self, video_url, audio_url):
        """The chunklists of the picture and of the sound."""
        texts = []
        for url in (video_url, audio_url):
            try:
                text = self.session.get(url, headers=self.headers,
                                        cookies=self.cookies, timeout=15).text
            except Exception as e:
                self.logger.warning(f"Could not fetch a rendition playlist: {e}")
                return None
            if '#EXTM3U' not in text:
                return None
            texts.append(text)
        return texts

    def refreshRenditionPlaylists(self):
        """Fetch the chunklists of the renditions again.

        ffmpeg reads them from local files, and a chunklist holds only a
        few seconds of the stream, so they have to be refreshed often.
        """
        urls = getattr(self, '_rendition_playlist_urls', None)
        paths = getattr(self, '_rendition_playlist_paths', None)
        if not urls or not paths:
            return False
        texts = self._fetchRenditionPlaylists(*urls)
        if texts is None:
            return False
        base = urls[0].rsplit('/', 1)[0] + '/'
        try:
            self._writeRenditionPlaylist(paths[0], texts[0], base)
            self._writeRenditionPlaylist(paths[1], texts[1], base)
        except OSError:
            return False
        return True

    @staticmethod
    def _writeRenditionPlaylist(path, text, base_url):
        """Write a chunklist with absolute urls.

        The segment urls, the init section and the partial segments of an
        LL-HLS stream are relative to the address of the chunklist. Read
        from a local file they would point nowhere, so they are made
        absolute first.
        """
        lines = []
        for line in text.splitlines():
            line = line.rstrip()
            if line.startswith('#EXT-X-MAP:') or line.startswith('#EXT-X-PART:'):
                line = re.sub(r'URI="([^"]+)"',
                              lambda m: 'URI="%s"' % urljoin(base_url, m.group(1)),
                              line)
            elif line and not line.startswith('#'):
                line = urljoin(base_url, line)
            lines.append(line)
        tmp_path = path + ".tmp"
        with open(tmp_path, 'w') as handle:
            handle.write('\n'.join(lines) + '\n')
        os.replace(tmp_path, path)

    def getWantedResolutionPlaylist(self, url):
        try:
            variants = self.getPlaylistVariants(url)
            if type(variants) is tuple:
                sources, variant_m3u8 = variants
            else:
                sources, variant_m3u8 = variants, None
            if sources is None:
                return None

            if len(sources) == 0:
                self.logger.error("No available sources")
                return None

            for source in sources:
                width, height = source['resolution']
                if width < height:
                    source['resolution_diff'] = width - WANTED_RESOLUTION
                else:
                    source['resolution_diff'] = height - WANTED_RESOLUTION

            sources.sort(key=lambda a: abs(a['resolution_diff']))
            selected_source = None

            if WANTED_RESOLUTION_PREFERENCE == 'exact':
                if sources[0]['resolution_diff'] == 0:
                    selected_source = sources[0]
            elif WANTED_RESOLUTION_PREFERENCE == 'closest' or len(sources) == 1:
                selected_source = sources[0]
            elif WANTED_RESOLUTION_PREFERENCE == 'exact_or_least_higher':
                for source in sources:
                    if source['resolution_diff'] >= 0:
                        selected_source = source
                        break
            elif WANTED_RESOLUTION_PREFERENCE == 'exact_or_highest_lower':
                for source in sources:
                    if source['resolution_diff'] <= 0:
                        selected_source = source
                        break
            else:
                self.logger.error('Invalid value for WANTED_RESOLUTION_PREFERENCE')
                return None

            if selected_source is None:
                self.logger.error("Couldn't select a resolution")
                return None

            if selected_source['resolution'][1] != 0:
                frame_rate = ''
                if selected_source['frame_rate'] is not None and selected_source['frame_rate'] != 0:
                    frame_rate = f" {selected_source['frame_rate']}fps"
                self.logger.info(f"Selected {selected_source['resolution'][0]}x{selected_source['resolution'][1]}{frame_rate} resolution")
            selected_source_url = selected_source['url']
            if variant_m3u8 is not None:
                # The audio group the selected variant declares, so the local
                # master only advertises the rendition we actually want.
                wanted_audio_group = None
                for playlist in variant_m3u8.playlists:
                    if playlist.uri == selected_source_url:
                        wanted_audio_group = getattr(playlist.stream_info, 'audio', None)
                        break
                return self.constructMasterPlaylist(url, selected_source_url, variant_m3u8,
                                                    wanted_audio_group)
            return urljoin(url, selected_source_url)
        except BaseException as e:
            self.logger.error("Can't get playlist, got some error: " + str(e))
            traceback.print_tb(e.__traceback__)
            return None

    def getVideoUrl(self):
        pass

    def progressInfo(self, p):
        if p['status'] == 'downloading':
            self.log("Downloading " + str(round(float(p['downloaded_bytes']) / float(p['total_bytes']) * 100, 1)) + "%")
        if p['status'] == 'finished':
            self.log("Show ended. File:" + p['filename'])

    @property
    def outputFolder(self):
        return str(os.path.join(DOWNLOADS_DIR, self.username + ' [' + self.siteslug + ']'))

    def genOutFilename(self, create_dir=True):
        folder = self.outputFolder
        if create_dir:
            os.makedirs(folder, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = os.path.join(folder, f'{self.username}-{timestamp}.{CONTAINER}')
        return filename

    @classmethod
    def fromConfig(cls, data):
        instance = cls(username=data['username'])
        instance.running = data.get('running', True)
        instance.country = data.get('country')
        instance.gender = cls._gender_from_config(data.get('gender'))
        return instance

    @staticmethod
    def _gender_from_config(value):
        """The configuration stores the gender as a plain number.

        It has to be turned back into the enum, otherwise everything that
        expects `streamer.gender.value` breaks after a restart.
        """
        if value is None or isinstance(value, Enum):
            return value
        try:
            return Gender(value)
        except ValueError:
            return Gender.UNKNOWN

    def export(self):
        return {
            "site": self.site,
            "username": self.username,
            "running": self.running,
            "country": self.country,
            "gender": self.gender.value if isinstance(self.gender, Enum) else self.gender,
        }

    @staticmethod
    def str2site(site: str):
        site = site.lower()
        for sitecls in LOADED_SITES:
            if site == sitecls.site.lower() or \
                    site == sitecls.siteslug.lower() or \
                    site in sitecls.aliases:
                return sitecls
        return None

    @staticmethod
    def createInstance(username: str, site: str = None):
        if site:
            site_cls = Bot.str2site(site)
            if site_cls:
                return site_cls(username)
            else:
                raise Exception('No such site')
        return None


class RoomIdBot(Bot):
    def __init__(self, username, room_id=None):
        self.room_id = None
        super().__init__(username)

        if room_id and username:
            self.room_id = room_id

        if self.room_id is None and username.isnumeric():  # Username might be the room ID
            username_real = self.getUsernameFromRoomId(username)
            if username_real is not None:  # Username might not be the room ID even though it is numeric
                self.logger.debug(f'Found username: {username_real}')
                self.room_id = username
                self.setUsername(username_real)

        if self.room_id is None:  # We need to get the room ID
            self.room_id = self.getRoomIdFromUsername(username)
            if self.room_id:
                self.logger.debug(f'Found room ID: {self.room_id}')

        if self.room_id is None:  # Still no room ID, streamer probably does not exist
            self.logger.warning(f'Room ID not found')
            self.sc = Status.NOTEXIST

        self.logger = self.getLogger()
        self.url = self.getWebsiteURL()

    @classmethod
    def fromConfig(cls, data):
        instance = cls(username=data['username'], room_id=data.get('room_id'))
        instance.running = data.get('running', True)
        return instance

    def export(self):
        data = super().export()
        data['room_id'] = self.room_id
        return data

    def getRoomIdFromUsername(self, username):
        return None

    def getUsernameFromRoomId(self, room_id):
        return None

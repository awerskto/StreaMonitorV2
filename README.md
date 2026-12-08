# StreaMonitorV2

A recording manager for live cam sites with a reworked web interface,
a metadata index and a media pipeline. Based on the fork of
`lossless1024/StreaMonitor` (via `Wado729/StreaMonitor`); this repository
carries the interface and the pipeline work on top of it.

Author: awerskto (awerskto@users.noreply.github.com)

---

## Screenshots

The private data is blurred in every screenshot: the thumbnails, the
account names, the folder names and the titles of the recordings.

| | |
|---|---|
| ![Accounts](docs/screenshots/01-accounts.png) | ![Library](docs/screenshots/02-library.png) |
| Accounts: filters, chips, bulk actions and the add form in one top bar row. Sortable columns. | Library: the folder list on the right shows the poster of the newest recording. |
| ![Player and scrub](docs/screenshots/03-player-scrub.png) | ![Accounts sorted](docs/screenshots/04-accounts-sorted.png) |
| The player with the scrub storyboard: moving the pointer through the lower part of a thumbnail skims the recording. | The columns sort by a click on the header. |
| ![Language switcher](docs/screenshots/05-language.png) | ![Collapsed sidebar](docs/screenshots/06-sidebar-collapsed.png) |
| Fifteen languages with drawn flags, next to the dark mode switch. | The collapsed sidebar stacks the two footer buttons. |
| ![Light theme](docs/screenshots/07-light-theme.png) | ![Player](docs/screenshots/08-player.png) |
| The same interface in the light theme. | The player: original or 360p proxy, download, favourites, delete with confirmation. |
| ![Notifications](docs/screenshots/09-notifications.png) | ![Channel preview](docs/screenshots/10-channel-preview.png) |
| The bell in the top bar: the channels that are being recorded right now and the events of the channels you follow. A red dot marks what was not read yet. | The preview of a channel: start or stop the recording, clear the folder, delete the profile, and the level of its notifications. |

---

## What changed against the base project

### The interface

- **One skin, one API.** The three htmx skins (truck-kun, shaftoverflow,
  kseen715) and their endpoints (`/api/data`, `/api/command`,
  `/api/basesettings`) are gone; everything runs through the JSON API under
  `/api/v2/*` and the SPA skin `tube` — vanilla JavaScript (ES modules), no
  build step, no Node in production. That removed ~24 000 lines.
- **Scrub storyboard.** The animated hover preview is replaced by a sprite
  with twenty frames, one every 5% of the recording, arranged in a 5x4 grid.
  Moving the pointer through the lower third of a thumbnail shows the frame
  of that position, so the whole recording can be skimmed without opening
  it. One file means one request.
- **Media pipeline.** After a recording finishes a poster and the storyboard
  are built (hardware acceleration when available, silent CPU fallback,
  retry, atomic rename, `*.part`), and the metadata lands in SQLite under
  `DOWNLOADS_DIR/.cache/`: duration, resolution, the display size from the
  rotation and the pixel aspect ratio. Recordings made before the pipeline
  existed are picked up on startup.
- **Vertical videos.** A recording from a phone is displayed upright: the
  rotation and the sample aspect ratio are read from the metadata, the
  thumbnails and the storyboard keep the real proportions, nothing is
  cropped or stretched.
- **Interface graphics.** A logo, illustrations for the empty states
  (no folders, no recordings, no favourites), a film strip placeholder for a
  card without a poster, and drawn flags for the languages. All inline SVG,
  so they follow the dark and the light theme and stay crisp.
- **Fifteen languages.** The browser language is used when nothing was
  chosen, English is the fallback; the choice is stored and the switcher
  with the drawn flags sits next to the dark mode switch.
- **Sortable columns** in the account list (click the header, click again to
  reverse), and the two statuses the list shows most — "Not running" and
  "Offline for a long time" — are in the status filter now.
- **A tidy top bar.** The filters, the chips, the bulk actions and the add
  form share one row next to the title; the collapsed sidebar stacks the two
  footer buttons inside the narrow column.
- **The preview of a channel.** The library view shows the recordings of
  the selected channel, and its header acts on the channel itself: start or
  stop the recording, clear the folder (the recording that runs right now is
  kept), delete the profile (the channel leaves the monitored list, the
  recordings stay).
- **Notifications.** A bell in the top bar shows the channels that are
  being recorded right now and the events of the channels you follow — a
  channel went live, a recording ended, a recording is ready. Every channel
  has a level, the way the subscription bell of a video platform has one:
  *All*, *Only live* or *Off*. A red dot marks the notifications that were
  not read yet.

### The recording quality

- **A/V desync on Chaturbate fixed.** The master playlist declares several
  audio groups and ffmpeg opened all of them; together with an expiring
  session token in the chunklist URLs this desynchronised the renditions.
  One audio rendition is used and the playlist is refreshed while the
  recording runs. Measured: ~0.02 s of drift after six minutes.

### Robustness

- **The pipeline runs in the live application.** `main()` returned
  immediately, the interpreter entered its shutdown phase and
  `concurrent.futures` stopped accepting work: the media pipeline never
  produced a thumbnail in the running application, while every unit test
  was green. The main thread now waits for the shutdown event.
- **Self healing.** A hook that fails (no codec, no space, a timeout) left
  the recording without a thumbnail forever; the sweep requeues the missing
  artifacts. The backfill is limited and does not run the user command of
  `STRMNTR_POST_RECORD_CMD` over the whole history.
- **Low disk.** The out of space detector stops the recordings instead of
  closing the whole application, and the proxy skips its work below the
  free space threshold.
- **A budget for the recordings.** A night session with 28 channels wrote
  51 GB and filled the disk. The recordings may now use at most
  `STRMNTR_MAX_DISK_GB` (20 GB by default), and at least
  `STRMNTR_MIN_FREE_GB` (10 GB) of the disk has to stay free. The budget
  is shown in the account list next to the free space.
- **No orphaned recording processes.** `ffmpeg` got its own process group
  and `PR_SET_PDEATHSIG`, so a killed application leaves no process behind
  that keeps writing to the disk. The application sweeps the recording
  processes of a previous run at startup, and only one instance may run at
  a time.
- **The gender survived a restart.** It was saved to `config.json` as a
  number and not converted back into the enum, which made the accounts API
  answer with HTTP 500 after every restart.
- **Fresh assets.** The stylesheets and the JavaScript modules are
  revalidated on every load; the browser previously kept an old module after
  an update, which made the interface look broken.

### Security

- **CSRF.** A page on another origin could start a streamer with the cached
  basic authentication. Every request that changes something has to carry
  the `X-Requested-With` header of the application and, when the browser
  sends an `Origin`, it has to be the origin of the request.
- **Deletion narrowed.** `DELETE` of a recording accepted any file inside
  the downloads folder, including the database. It is a video file now, the
  cache of the application is refused, and a recording that is still being
  written is refused with 409.
- **Path handling.** Every path that comes from the client goes through
  `safe_join`.

### Performance

- The video list counts and pages in SQL (`LIMIT`/`OFFSET`) instead of
  loading the whole folder and slicing it in Python.
- The account list reads the statistics of every account with one
  `GROUP BY` instead of one query per account.
- The payload of a folder is built only for the page the client asked for.

### Tests

174 pytest tests, among them headless Chromium browser tests of the
accounts view, the library, the scrub storyboard, the notifications and the
language switcher, plus regression tests for the incidents above.

---

## Running

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python Downloader.py
```

The web interface listens on port 5000 (configurable with
`STRMNTR_PORT`), user `admin`, password from `STRMNTR_PASSWORD`.
The tests need the development requirements:

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests/
```

## Docker

The workflow **Build and Push Docker Image** builds the image on every
push and pushes it to `ghcr.io/awerskto/streamonitor:<branch>`. The
package is private, so the docker daemon has to be logged in first:

```bash
docker login ghcr.io   # a token with the scope read:packages
docker compose up -d
```

The compose file mounts the recordings (`./downloads`), the configuration
(`./config.json`) and the directory of the keys of StripChat
(`./stripchat_keys`) into the container. The keys are not part of the
repository: they are fetched at runtime and cached in
`stripchat_keys/stripchat_mouflon_keys.json`. Put your own `pkey:pdkey`
pairs in that file if you have any.

Without docker:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python Downloader.py
```

## Configuration

Every parameter of `parameters.py` can also be set as an environment
variable prefixed with `STRMNTR_`; see [.env.example](.env.example) for the
full list. The settings that matter the most:

```
STRMNTR_PORT=5090          the port of the web interface
STRMNTR_PASSWORD=admin      the password of the web interface
STRMNTR_DOWNLOAD_DIR=downloads   where the recordings are stored
STRMNTR_MAX_DISK_GB=20     the budget of the recordings
STRMNTR_MIN_FREE_GB=10     the space that has to stay free on the disk
STRMNTR_THUMBS=on          generate posters and the storyboard
STRMNTR_HWACCEL=auto       auto|off|nvenc|vaapi|qsv|amf|videotoolbox
STRMNTR_FFMPEG_STALL_TIMEOUT=45  stop a recording that stops producing output (0 = off)
STRMNTR_CB_LOCAL_RENDITIONS=1  Chaturbate: start the picture and the sound together
```

## Disclaimer

This program is only a proof of concept and education project, I don't
encourage anybody to use it. Most (if not every) streamers disallow
recording their shows. Please respect their wish. If you don't, and you
record them despite this request, please don't ever publish or share any
recordings. If you either record or share the recorded shows, you might be
legally punished. Also, please don't use this tool for monetization in any
way.

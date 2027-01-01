# Tapsave

Save videos, music and images on iOS from the share sheet, using Shortcuts, a-Shell and yt-dlp.

Tapsave is a Python program that runs inside [a-Shell](https://holzschu.github.io/a-Shell_iOS/) and a
single shortcut that drives it. You share a link to the shortcut, pick what you want from a menu, and the
file ends up in the Photos app or in Files. It also converts videos that are already on the phone, follows
channels for new uploads, and has a few link utilities (shortening, removing tracking parameters, QR codes).

The program updates itself from this repository, and upgrades yt-dlp and its other dependencies with pip.

## Table of Contents

- [Security](#security)
- [Background](#background)
- [Install](#install)
- [Usage](#usage)
- [Configuration](#configuration)
- [Download engines](#download-engines)
- [Subscriptions](#subscriptions)
- [Converting files](#converting-files)
- [Link tools](#link-tools)
- [Files and folders](#files-and-folders)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [Contributing](#contributing)
- [License](#license)

## Security

Most work happens on the device. A few features send data to third parties:

- The tikwm fallback for TikTok sends the TikTok URL to tikwm.com. It is only used after yt-dlp and
  gallery-dl have failed. Turn it off with `tapsave config alt.tikwm false`.
- Shortening a link sends it to is.gd, da.gd, v.gd or ulvis.net. Short links are public and cannot be
  deleted, so do not shorten private links.
- cobalt is only used when you configure an instance yourself. That instance receives the URLs you save.
- Releases are signed by a third-party signing service, which receives the shortcut file. The file is
  the same as `src/Tapsave.plist` in this repository and contains no personal data.

Logging in through a-Shell's browser stores the site's cookies in a-Shell's Safari cookie store. yt-dlp,
gallery-dl and instaloader read them from there. They are not copied anywhere else.

Do not use Tapsave to download content you do not have the right to download, or in ways that break a
service's terms of use.

## Background

iOS does not let apps run arbitrary command-line tools, but a-Shell ships Python, ffmpeg and pip, and it
exposes Shortcuts actions to run commands and exchange files. Tapsave is built on that.

Design choices:

- One shortcut with a menu, which only passes the shared text to a-Shell and saves the results.
- The logic lives in a Python package, so it can be tested off the device and updated from GitHub
  without reinstalling the shortcut.
- Social media links are routed per post type (for example, TikTok photo posts go to gallery-dl).
- When yt-dlp fails, other downloaders are tried before giving up.

Main dependencies, all installed with pip on first run:
[yt-dlp](https://github.com/yt-dlp/yt-dlp),
[gallery-dl](https://github.com/mikf/gallery-dl),
[instaloader](https://github.com/instaloader/instaloader),
[segno](https://github.com/heuer/segno),
[mutagen](https://github.com/quodlibet/mutagen) and
[certifi](https://github.com/certifi/python-certifi).
ffmpeg is the one bundled with a-Shell.

## Install

### Dependencies

- An iPhone or iPad with iOS 15 or later.
- [a-Shell](https://apps.apple.com/app/a-shell/id1473805438) from the App Store. a-Shell mini does not
  include ffmpeg, so merging, conversion and most audio features will not work with it.

### Shortcut

On the iPhone or iPad, open
<https://github.com/9ontheq/Tapsave/releases/latest/download/Tapsave.shortcut>
(or the short link <https://is.gd/V1hBQm>), then open the downloaded file in the Shortcuts app.
Both links always point to the newest [release](https://github.com/9ontheq/Tapsave/releases/latest),
which also has a QR code of the link. To build the shortcut yourself instead, see
[Build the shortcut](#build-the-shortcut).

For the Japanese version (日本語版), open
<https://github.com/9ontheq/Tapsave/releases/latest/download/Tapsave-ja.shortcut> instead. Its menus and
messages are in Japanese, and it is called Tapsave-ja.

Keep the name (Tapsave, or Tapsave-ja), because a-Shell returns results to the shortcut by name. In the
shortcut's details, make sure Show in Share Sheet is on.

### Build the shortcut

The shortcut's source is [src/Tapsave.plist](src/Tapsave.plist), and
[src/Tapsave-ja.plist](src/Tapsave-ja.plist) for the Japanese version. The steps are the same for both.

1. Download `src/Tapsave.plist`.
2. Change the extension from `.plist` to `.shortcut`.
3. Sign the shortcut with Apple, in one of these ways:
   - On a Mac, with the `shortcuts sign` command
     ([Apple documentation](https://support.apple.com/guide/shortcuts-mac/run-shortcuts-from-the-command-line-apd455c82f02/mac)):
     `shortcuts sign --mode anyone --input Tapsave.shortcut --output Tapsave-signed.shortcut`
   - On an iPhone or iPad, with a shortcut that signs through a remote Mac, such as
     [Shortcuts Source Helper](https://routinehub.co/shortcut/10060/) by gluebyte. Give it the
     unmodified `.plist` file, without changing the extension.
   - On any computer with Python, with `python3 dev/sign_shortcut.py`, which sends the file to the
     [Shortcuty](https://sign.shortcuty.app/) signing service and writes `dist/Tapsave.shortcut`.
     This is how the releases are signed.
4. Open the signed file on the iPhone or iPad to import it.

To look at the actions without signing, do steps 1 and 2, then touch and hold the `.shortcut` file in
the Files app and choose Quick Look.

### First run

Run the shortcut once. If Tapsave is not installed yet, it downloads `bootstrap.py` from this repository,
which unpacks the program into `~/Documents/tapsave` and installs the dependencies. To do the same by
hand, run this in a-Shell:

```sh
curl -sL https://raw.githubusercontent.com/9ontheq/Tapsave/master/bootstrap.py -o boot.py && python3 boot.py
```

### Updating

Updates are automatic. At the start of each download, Tapsave reads `update.json` from the `master` branch
at most once every 24 hours. When the version there is newer, it downloads the repository tarball and
replaces `~/Documents/tapsave`, keeping the previous version in `~/Documents/tapsave.bak`. The new version
is used from the next run.

The dependencies are upgraded every 72 hours. If pip fails, each package is retried on its own, so one
package that cannot be installed does not block the others. More > Diagnostics lists packages that
could not be installed. If a download fails in a way that looks like a site change,
yt-dlp is upgraded right away and the download is retried once.

To update immediately, choose More > Update in the shortcut, or run `tapsave update`. To go back to the
previous version, run `tapsave update --rollback`.

When `update.json` lists a newer shortcut version, the shortcut offers to download it from the latest release.

## Usage

Share a link (or copy it and run the shortcut). The shortcut first shows a short menu that fits what
was shared:

| Shared | Menu |
| --- | --- |
| YouTube video | Save video, Save audio, Save thumbnail, Video (quality & options), Link tools |
| YouTube channel or playlist | Playlist, Subscribe (video), Subscribe (audio), Save only this video, Link tools |
| TikTok, Instagram, X, Facebook, Reddit, Pinterest, Bluesky, Threads | Save video / photos (the Social item), Save as GIF, Save audio, Save thumbnail, Link tools |
| Any other link | Save video, Save audio, Save images, Save thumbnail, Link tools |
| Videos or photos | Convert my videos, Share photos without location |

Each short menu ends with All options, which opens the full menu. Running the shortcut with nothing
shared and no link in the clipboard opens the full menu directly:

| Menu item | What it does |
| --- | --- |
| Save video | Asks for the resolution (1080p, 4K, 1440p, 720p, 480p, 360p or best), then saves the closest one in a format the Photos app plays (H.264 or HEVC with AAC). |
| Video (quality & options) | Choose the resolution and frame rate, clip a section, remove sponsor segments or embed subtitles. |
| Save audio | m4a, mp3 or the original format, with cover art and tags, or a ringtone. |
| Social (TikTok, Instagram, X) | Detects the post type and saves videos, photo slideshows or carousels. |
| Save as GIF | Saves the post's video as an animated GIF to Photos. X (Twitter) "GIFs" are really MP4 videos; this turns them back into GIFs (up to 480 px wide, 15 fps). Needs the full a-Shell (ffmpeg). |
| Playlist | The whole playlist or a range of it, as video or audio. |
| Subscriptions | Follow channels and playlists and save new uploads. See [Subscriptions](#subscriptions). |
| Save thumbnail | The largest available thumbnail of a video or page. |
| Convert my videos | Compress, make a GIF, trim (with a preview), make a ringtone, extract audio, re-encode or remove location. See [Converting files](#converting-files). |
| Share photos without location | Re-saves photos as JPEG without metadata and opens the share sheet. |
| Link tools | Shorten, clean, expand, or make a QR code. See [Link tools](#link-tools). |
| More | Video info, gallery-dl, other engines, resume, update, history, diagnostics, log in, test saving, clean up, setup. |

On iOS 27 or later with a-Shell 2.4.2 or later, the work runs in the background with a-Shell's Execute Long
Command action: a-Shell does not open, Shortcuts shows the progress, and you can switch to other apps while
it runs. The shortcut checks the iOS and a-Shell versions each time and uses the method below otherwise.

On older versions, a-Shell opens while a download runs and shows a status screen with the current step and a
progress bar. Keep it in the foreground, because iOS suspends it in the background.
When the job is done, a-Shell calls the shortcut again, which saves the files and shows a notification.

Some sites need you to be logged in, Instagram in particular. Choose More > Log in, pick the site, and log
in in a-Shell's browser. Then swipe back to a-Shell and run the shortcut again.

### CLI

Everything the shortcut does is also available from a-Shell:

```sh
alias tapsave='python3 ~/Documents/tapsave/tapsave.py'

tapsave video 'https://youtu.be/jNQXAC9IVRw'
tapsave video URL -q 720 --fps 60
tapsave video URL --section 1:00-2:30 --sponsorblock
tapsave audio URL -a mp3
tapsave video URL --playlist --items 1-10
tapsave auto URL                 # decide between video and images
tapsave gallery URL              # images with gallery-dl
tapsave video URL --engine tikwm
tapsave info URL
tapsave thumb URL
tapsave short URL | tapsave clean URL | tapsave expand URL | tapsave qr URL --short
tapsave convert compress IMG_0001.MOV --target-mb 25
tapsave sub add URL | tapsave sub list | tapsave sub remove 1 | tapsave sync
tapsave resume | tapsave history | tapsave doctor | tapsave update | tapsave cleanup | tapsave setup
```

Without a URL, the clipboard is used. Run `tapsave --help` for all options.

## Configuration

Settings are read from `~/Documents/tapsave-data/config.json`, which you can edit in the Files app. Only
the keys you set override the defaults. Single values can also be set from the command line, for example
`tapsave config video.quality 720`.

| Key | Default | Meaning |
| --- | --- | --- |
| `video.quality` | `"1080"` | Maximum height, or `"best"`. |
| `video.fps` | `0` | Preferred frame rate (0 for no preference). |
| `video.compat` | `true` | Prefer codecs the Photos app can play. |
| `video.subs`, `video.subs_langs` | `false`, `["ja", "en"]` | Embed subtitles in these languages. |
| `video.sponsorblock` | `false` | Remove sponsor segments on YouTube. |
| `video.save`, `audio.save`, `image.save` | `photos`, `files`, `photos` | Where files go: `photos`, `files` or `share`. |
| `audio.format` | `"m4a"` | `m4a`, `mp3`, `opus`, `flac`, `wav` or `best`. |
| `audio.thumbnail` | `true` | Embed cover art. |
| `image.zip_over` | `60` | Zip image posts with more files than this. |
| `playlist.zip_over` | `15` | Zip playlists with more files than this (0 to never zip). |
| `sns.tiktok_photo_audio` | `false` | Also save the music of TikTok photo posts. |
| `subs.latest` | `3` | How many of the newest items of each subscription are checked. |
| `links.services` | `["isgd", "dagd", "vgd", "ulvis"]` | Link shorteners, in the order they are tried. |
| `links.clean_before_shorten` | `true` | Remove tracking parameters before shortening. |
| `alt.enabled` | `true` | Use fallback engines when yt-dlp fails. |
| `alt.instaloader`, `alt.tikwm`, `alt.direct`, `alt.pytubefix` | `true` | Enable individual fallback engines. |
| `alt.cobalt_url`, `alt.cobalt_api_key` | `""` | A cobalt instance to use as the last fallback. |
| `lang` | `""` | Language of messages: `en` or `ja`. Empty means the shortcut's language, or `LANG` in a terminal. |
| `cookies` | `"auto"` | `auto`, `safari`, `none`, or the path to a cookies.txt file. |
| `keep_copy` | `false` | Keep a copy of every download in `tapsave-data/library`. |
| `big_file_mb` | `800` | Files larger than this stay in Files > On My iPhone > a-Shell > Tapsave instead of being handed to Shortcuts. |
| `return_on_error` | `true` | Return to the shortcut on errors. Set to `false` to stay in a-Shell and read the log. |
| `update.repo`, `update.branch` | `"9ontheq/Tapsave"`, `"master"` | Where updates come from. |
| `update.check_hours`, `update.deps_hours` | `24`, `72` | Update intervals (0 to disable). |
| `update.auto_apply` | `true` | Install new versions automatically. |

## Download engines

yt-dlp is used for most sites. For social media, the URL decides which tool is tried first:

| URL | Tried in order |
| --- | --- |
| `tiktok.com/@user/video/...` | yt-dlp, gallery-dl, tikwm |
| `tiktok.com/@user/photo/...` | gallery-dl, tikwm |
| `instagram.com/reel/...` | yt-dlp, gallery-dl, instaloader |
| `instagram.com/p/...` | gallery-dl, yt-dlp, instaloader |
| `instagram.com/stories/...` | gallery-dl (needs login) |
| `x.com/.../status/...` | yt-dlp, gallery-dl |
| `youtube.com`, `youtu.be` | yt-dlp |
| Direct links to `.mp4`, `.m3u8`, `.mp3` and similar | yt-dlp, direct |

Short links (`vm.tiktok.com`, `instagram.com/share/...`, `t.co` and others) are resolved first, and
tracking parameters are removed. Social media files are named `user_id.ext`.

If cobalt is configured, it is tried last for every site. To use only one engine, choose
More > Try another engine, or pass `--engine` on the command line.

Notes on the fallback engines:

- instaloader needs a login for most posts. It uses the cookies from More > Log in.
- tikwm is a free public API with a rate limit of roughly one request per second.
- direct downloads plain files over HTTP and HLS streams with ffmpeg.
- cobalt needs an instance. The public api.cobalt.tools requires a browser challenge (Turnstile) and cannot
  be used. Run your own ([instructions](https://github.com/imputnet/cobalt/blob/main/docs/run-an-instance.md))
  or use one that gives you an API key, then set `alt.cobalt_url` and, if needed, `alt.cobalt_api_key`.

Section clipping, SponsorBlock and subtitles only work with yt-dlp.

pytubefix, an independent YouTube library, is supported as a fallback for YouTube when it is installed,
but it is not installed automatically: since version 10 it needs Node.js and aiohttp, which cannot be
installed in a-Shell.

Other tools that were considered and left out: youtube-dl (no longer maintained), you-get (rarely
updated), Invidious and Piped (instances are blocked by YouTube), lux and N_m3u8DL-RE (Go and .NET
programs, which a-Shell cannot run), and streamlink (its native dependencies may not install in a-Shell).

## Subscriptions

Share a channel (for example `https://www.youtube.com/@name`) or a playlist and choose
Subscriptions > Subscribe. Videos that already exist are marked as seen, so only later uploads are saved.
Use `tapsave sub add URL --include-existing` to also save the newest ones.

Subscriptions > Sync now checks each subscription and saves what is new. Saved items are recorded in
`tapsave-data/archive.txt`, yt-dlp's download archive, so nothing is downloaded twice.

To sync automatically, create a personal automation in the Shortcuts app:

1. Open Automation and add a new one, for example "Time of Day" at 07:00, set to run immediately.
2. Add a Text action containing `tapsave-sync`.
3. Add a Run Shortcut action for Tapsave, with the text as its input.

When the shortcut receives `tapsave-sync`, it skips the menu and runs the sync.

## Converting files

Convert my videos works on videos shared from Photos or Files. If a link or nothing was shared, it asks
you to pick videos from Photos. The shortcut copies them into a-Shell's shared folder with the Put File
action, and ffmpeg converts them.

| Operation | Command | Result |
| --- | --- | --- |
| Compress | `convert compress --target-mb 25` | H.264 MP4 under the given size. The resolution is lowered when the bitrate would be too low. |
| GIF | `convert gif --section 0:05-0:12` | Up to 480 px wide (never enlarged), 12 fps, with a generated palette. |
| Trim by time | `convert trim --section 0:10-1:30` | Cut without re-encoding. The start moves to the nearest keyframe. |
| Ringtone | `convert ringtone [--section 0:10-0:40]` | m4a of up to 30 seconds with short fades. A longer input is cut to its first 30 seconds. |
| Extract audio | `convert audio [-a mp3]` | m4a (copied without re-encoding if the track is AAC) or another format. |
| H.264 | `convert h264` | H.264 and AAC MP4, for devices and sites that do not take HEVC. |
| Remove metadata | `convert strip` | Removes location and other metadata from videos (no re-encoding) and JPEG photos (lossless). |

Encoding uses the hardware encoder (VideoToolbox) when ffmpeg offers it, and libx264 otherwise.

Trim (with preview) does not use a-Shell. It opens the Trim Media action, where you can play the video or
audio while you drag the ends, then saves the result to Photos or shares it.

### Ringtones

Make a ringtone is in Save audio (for a link) and in Convert my videos (for a video from Photos or an audio
file from Files). The shortcut opens Trim Media so you can choose the part while listening, then a-Shell
makes the ringtone and the shortcut opens the share sheet.

To use the file:

- iOS 26 or later: in the share sheet, choose Use as Ringtone.
- Older iOS: save it to Files, open it in GarageBand, and choose Share > Ringtone.

The Music app cannot be filled from the phone itself. Files added there have to come from a computer
(Finder, Apple Devices or iTunes) or from iCloud Music Library.

Share photos without location does not use a-Shell. It converts the photos to JPEG with the Convert Image
action, with Preserve Metadata turned off, and shares the copies or saves them to Photos.

## Link tools

| Item | Command | What it does |
| --- | --- | --- |
| Shorten URL | `tapsave short URL` | Removes tracking parameters, then shortens with is.gd, falling back to da.gd, v.gd and ulvis.net. |
| Remove tracking | `tapsave clean URL` | Removes `utm_*`, `fbclid`, `gclid`, `si`, `igsh` and similar parameters. Amazon product pages become `/dp/ASIN`. |
| Expand short link | `tapsave expand URL` | Follows redirects without loading the page and lists each step. |
| QR code | `tapsave qr URL [--short]` | A PNG QR code, optionally of the shortened link. |

The resulting link is copied to the clipboard. Shorten, clean and expand run inside the a-Shell extension,
so the shortcut does not switch apps. If that fails, it falls back to running in the app.

TinyURL is not used: links created through its free API now open a "deprecated" preview page.

## Files and folders

```
$SHORTCUTS/               a-Shell's shared folder, the only one its Shortcuts actions can access
  tapsave/                copy of the program, used by the link tools in the extension
  tapsave-outbox/         finished files waiting for the shortcut; emptied on the next run
~/Documents/
  tapsave/                the program; replaced by updates
  tapsave.bak/            the previous version
  tapsave-data/           settings and state; never touched by updates
    config.json
    history.jsonl
    subscriptions.json
    archive.txt
    work/                 unfinished downloads, used by resume
    library/              copies, when keep_copy is true
    state/
```

## Troubleshooting

Downloads that suddenly fail are usually caused by site changes. Tapsave upgrades yt-dlp and retries once,
then tries the fallback engines. More > Update upgrades everything manually.

| Problem | What to try |
| --- | --- |
| Age-restricted, private or members-only videos | Log in with More > Log in. |
| Instagram fails | Log in. After many downloads in a short time Instagram blocks requests for a while. |
| X fails | Videos work without login. Sensitive posts, protected accounts and some image posts need a login. |
| The file went to Files instead of Photos | The format (VP9, AV1) does not play in Photos. Keep `video.compat` on. |
| The download stops | On iOS 26 or earlier, keep a-Shell in the foreground (iOS 27 runs it in the background). More > Resume last download continues it. |
| Very large videos are not saved to Photos | Since iOS 27.2, a-Shell's Get File has to load files into memory ([a-Shell issue 1138](https://github.com/holzschu/a-shell/issues/1138)), which fails for very large files. Files over `big_file_mb` stay in Files > On My iPhone > a-Shell > Tapsave; save them to Photos from there. |
| The shortcut reports a problem after a-Shell says Done | Run More > Test saving. It saves a small test video, image and text file and shows an alert after each step; the last alert shown tells which step fails. |
| The shortcut does not come back | The shortcut must be named Tapsave, or match `shortcut_name` in the config. |
| "No files to convert" | Start the conversion from the shortcut, or pass file paths to `tapsave convert`. |
| Sync saves nothing | New subscriptions only save uploads made after subscribing, unless `--include-existing` was used. |
| cobalt reports a missing API key | The public instance cannot be used. Configure your own. |
| An update broke something | Run `tapsave update --rollback`. If that fails: `cd ~/Documents && rm -rf tapsave && mv tapsave.bak tapsave`. |

More > Diagnostics shows the installed versions, ffmpeg, cookies and the update status.

## Development

The code does not depend on iOS and the tests run anywhere:

```sh
pip install yt-dlp gallery-dl instaloader segno mutagen pytubefix
python3 -m unittest discover -s tests
TAPSAVE_DATA=/tmp/tapsave python3 tapsave.py video URL
```

| Path | Contents |
| --- | --- |
| `tapsave.py` | Entry point. |
| `tapsave/cli.py` | Commands and the exchange with the shortcut. |
| `tapsave/media.py` | yt-dlp and gallery-dl, format selection, the fallback chain. |
| `tapsave/sites.py` | Per-site routing, short links, login hints. |
| `tapsave/alt.py` | Fallback engines: instaloader, tikwm, direct, cobalt, pytubefix. |
| `tapsave/convert.py` | ffmpeg conversions. |
| `tapsave/subs.py` | Subscriptions. |
| `tapsave/links.py` | Shortening, cleaning and expanding links. |
| `tapsave/extras.py` | Thumbnails and QR codes. |
| `tapsave/updater.py` | Self-update and dependency upgrades. |
| `tapsave/shortcut.py` | Result format sent back to the shortcut. |
| `tapsave/config.py`, `tapsave/env.py` | Settings, and differences between a-Shell and other systems. |
| `bootstrap.py` | Installer used on first run. |
| `src/Tapsave.plist` | The shortcut's source, generated by `shortcuts/build_shortcut.py`. |
| `shortcuts/build_shortcut.py` | Generates `src/Tapsave.plist`. |
| `dev/sign_shortcut.py` | Signs the shortcut through a signing service. |
| `dev/bump_version.py` | Sets the version in `VERSION` and `update.json`. |
| `dev/set_icloud_link.py` | Adds an iCloud link of the shortcut to a release. |
| `.github/workflows/` | Tests on every push; signed releases on tags. |

The shortcut is defined in `shortcuts/build_shortcut.py`. After changing it, regenerate the source and
commit both files. The tests fail when `src/Tapsave.plist` is out of date.

```sh
python3 shortcuts/build_shortcut.py
```

To publish a new version, bump the version, push to `master`, and push a tag:

```sh
python3 dev/bump_version.py 2.0.1 "Description of the change"   # add --shortcut 2.0.1 if the shortcut changed
git commit -am "v2.0.1" && git push
git tag v2.0.1 && git push origin v2.0.1
```

Installed copies pick up the new program within 24 hours of the push to `master`. The tag starts the
`release` workflow, which runs the tests, signs `src/Tapsave.plist` through the signing service, and
publishes a GitHub release with `Tapsave.shortcut` and the unsigned `Tapsave.plist`.

`--shortcut` sets the shortcut version in `update.json` and rebuilds `src/Tapsave.plist`. Users with an
older shortcut are then offered the new one, downloaded from `releases/latest/download/Tapsave.shortcut`.
Program-only releases do not ask anyone to reinstall the shortcut.

To also offer an iCloud link, add the released `Tapsave.shortcut` to the Shortcuts app, choose
Share > Copy iCloud Link, and run:

```sh
python3 dev/set_icloud_link.py v2.0.1 https://www.icloud.com/shortcuts/... --push
```

This puts the link at the top of the release's install links and sets `shortcut.url` in `update.json`,
so users with an older shortcut are sent to the iCloud link instead of the download URL. Without
`--push`, commit and push `update.json` yourself. `--notes-only` only edits the release notes.

The signing service is set by the repository variable `SIGNING_SERVICE`: `shortcuty` (the default),
`hubsign` with the secret `ROUTINEHUB_API_KEY`, or the URL of your own signing server. If the service is
down, run the workflow again later from the Actions tab with the tag as input, or sign on a Mac and
upload the file with `gh release upload v2.0.1 Tapsave.shortcut --clobber`.

## Contributing

Questions and bug reports go to [GitHub issues](https://github.com/9ontheq/Tapsave/issues). Pull requests
are welcome. Please run the tests before opening one.

## License

[MIT](LICENSE) © 2026 9ontheq

Tapsave installs its dependencies with pip and does not include their code. They have their own
licenses: yt-dlp is under the Unlicense, gallery-dl under GPL-2.0-only, mutagen under GPL-2.0-or-later,
instaloader under MIT, segno under BSD-3-Clause and certifi under MPL-2.0.

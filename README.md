# vidlint

A linter for video files. Point it at a video and a platform, and it tells
you exactly why the upload would be rejected, then fixes what can be fixed
with the least re-encoding.

```console
$ vidlint check promo.mp4 teaser.webm -p reels -p telegram-bot
promo.mp4
  h264 1280x720 30 fps · aac 44100 Hz 1 ch · 4.0 s · 1.5 MB
  ✗ Instagram Reels
      error   faststart              moov atom is at the end of the file, so playback cannot start until the upload is complete
      warning aspect                 aspect ratio is 16:9 (1280x720), expected 9:16
  ! Telegram Bot API (sendVideo)
      warning faststart              moov atom is at the end of the file, so playback cannot start until the upload is complete

teaser.webm
  vp9 2160x3840 30 fps · opus 48000 Hz 1 ch · 5.0 s · 1.2 MB
  ✗ Instagram Reels
      error   containers             container is matroska/webm, expected mp4 or mov
      error   video_codecs           video codec is vp9, expected h264 or hevc
      error   max_width              width is 2160 px, maximum is 1920
      error   audio_codecs           audio codec is opus, expected aac
  ! Telegram Bot API (sendVideo)
      warning containers             container is matroska/webm, expected mp4
      warning video_codecs           video codec is vp9, expected h264
      warning audio_codecs           audio codec is opus, expected aac

5 error(s), 5 warning(s)

$ vidlint fix teaser.webm -p reels
  - scale down to 1920x3412
  - re-encode video as h264
  - re-encode audio as aac, 48000 Hz, 1 ch
teaser.reels.mp4
  h264 1920x3412 30 fps · aac 48000 Hz 1 ch · 5.0 s · 6.1 MB
```

The exit code is non-zero when a file fails, so it drops into a script or a
CI job the same way a code linter does.

## Why

Upload APIs fail late and vaguely. A publishing job runs for a minute and
comes back with "media could not be processed"; the actual cause is a
`moov` atom at the wrong end of the file or 96 kHz audio. The specs that
would have told you are spread over help pages, and the usual defence is
to re-encode everything "to be safe", which costs time and quality.

vidlint keeps the specs as data, checks a file against them in
milliseconds (it reads headers, it does not decode), and when something is
wrong it changes only that.

## Install

Requires Python 3.11+ and FFmpeg (`ffmpeg` and `ffprobe` on `PATH`). No
Python dependencies.

```bash
pip install git+https://github.com/22savagexxx/vidlint
```

## Check

```bash
vidlint check clip.mp4 -p reels                  # one profile
vidlint check *.mp4 -p reels -p shorts           # several files, several profiles
vidlint check clip.mp4 -p reels --strict         # warnings fail too
vidlint check clip.mp4 -p reels --format json    # for scripts
vidlint check out/*.mp4 -p reels --format github # annotations in GitHub Actions
```

Errors are things the platform rejects. Warnings are things it advises
against.

## Fix

```bash
vidlint fix clip.mov -p reels             # writes clip.reels.mov next to it
vidlint fix clip.mp4 -p telegram-bot      # fit under the 50 MB bot limit
vidlint fix clip.mp4 -p reels --dry-run   # print the ffmpeg commands instead
```

The fixer does the least it can:

| What is wrong | What it does |
|---|---|
| Container or `moov` position | Rewrites the container. Streams are copied, so it takes about a second and loses nothing. |
| Audio codec, sample rate, channels | Re-encodes audio only; video is copied. |
| Video codec, frame size, frame rate, pixel format, interlacing | Re-encodes video, keeping the current codec if the platform allows it. |
| File too large | Two-pass encode at a bitrate computed from the limit and the duration. If that bitrate is too low for the frame size, the frame is scaled down as well. |
| Loudness out of range | Normalises to the middle of the target range. |

It will not change what the video *is* unless you say so:

- `--reframe pad` or `--reframe crop` allows changing the aspect ratio.
- `--trim` allows cutting the end off a file that is too long.
- `--strict` fixes warnings as well as errors.

When something cannot be fixed (a clip shorter than the minimum, a size
limit that would leave an unwatchable bitrate) it says so and why. The input
file is never overwritten, and the output is checked again before vidlint
reports success.

## Profiles

```console
$ vidlint profiles
reels          Instagram Reels
               14 required, 1 recommended · verified 2026-12-11
               https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media#reels-specs
shorts         YouTube Shorts
               1 required, 9 recommended · verified 2026-12-11
               https://support.google.com/youtube/answer/10059070
telegram-bot   Telegram Bot API (sendVideo)
               1 required, 4 recommended · verified 2026-12-11
               https://core.telegram.org/bots/api#sendvideo
youtube        YouTube (recommended upload settings)
               0 required, 7 recommended · verified 2026-12-11
               https://support.google.com/youtube/answer/1722171
```

Every bundled profile names the official page its numbers were read from
and the date. Only what that page states as a limit is an error; the rest
is a warning. There is no TikTok profile yet because its spec page could
not be verified first-hand, and a guessed profile is worse than none.

### Your own profile

A profile is a small TOML file, so a team's house rules or an ad network's
spec take a minute to write:

```toml
# house.toml
title = "Ad network X, in-feed"

[require]
containers = ["mp4"]
video_codecs = ["h264"]
aspect = ["9:16", "9:16"]
max_short_side = 1080
duration = [5, 60]
max_size_mb = 100
has_audio = true
loudness_lufs = [-16, -12]   # measured by decoding the audio
max_true_peak_db = -1

[recommend]
fps = [30, 30]
```

```bash
vidlint check clip.mp4 -p house.toml
```

A misspelt key is an error, not a check that silently never runs. The full
vocabulary is in [`rules.py`](src/vidlint/rules.py): one small function per
key.

## In CI

```yaml
- run: sudo apt-get install -y ffmpeg && pip install git+https://github.com/22savagexxx/vidlint
- run: vidlint check dist/video/*.mp4 -p reels --format github
```

## For agents

[vidlint-mcp](https://github.com/22savagexxx/vidlint-mcp) exposes the same
checks and fixes as MCP tools, plus a contact sheet so a model can look at
the video it is working on.

## Limits

- **It checks the file, not the account.** Limits that depend on the
  uploader (verified accounts, regional rollouts, ads versus organic) are
  out of scope.
- **Specs drift.** Each profile carries the date it was verified. If a
  platform changes a number, the fix is a one-line edit to a TOML file.
- **Header checks trust the headers.** Bitrate and frame rate come from
  what the container reports. Loudness is the only check that decodes.
- **Reframing is geometric.** `--reframe crop` cuts from the centre; it
  does not track faces.
- **Encoders:** H.264 and HEVC for video, AAC and Opus for audio. A profile
  that demands anything else can be checked but not fixed.

## Development

```bash
pip install -e '.[dev]'
ruff check .
pytest            # needs ffmpeg for the end-to-end tests; the rest run without it
```

## License

MIT

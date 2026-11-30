# Claud

Automatically reposts popular Twitch clips from **streamers who've given permission** to YouTube Shorts and TikTok.

```
Twitch Helix (clips) → title filter → rank → yt-dlp download → facecam detect → Whisper captions
  → Claude hook → ffmpeg 9:16 render → YouTube + TikTok      (SQLite: never double-post, retry failures up to 3x)
```

## Setup

Requires Python 3.10+ and `ffmpeg` (with libass) on the PATH.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[captions,dev]'
cp .env.example .env              # fill in API keys
cp config.example.yaml config.yaml  # add your streamers
```

### API credentials

| Platform | Where | Notes |
|---|---|---|
| Twitch | [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps) | Client ID + secret → `.env` |
| YouTube | Google Cloud Console → enable **YouTube Data API v3** → OAuth client (Desktop) | Save JSON as `secrets/youtube_client_secret.json`, then `claud auth youtube`. Default quota (10k units/day) allows ~6 uploads/day; request more if needed. Unverified apps' uploads may be locked private until the app passes Google's audit. |
| TikTok | [developers.tiktok.com](https://developers.tiktok.com/) → app with **Login Kit** + **Content Posting API**, scopes `video.publish` + `video.upload` | Keys → `.env`, then `claud auth tiktok`. Until TikTok audits the app, direct posts can only be `SELF_ONLY` (private). Set `mode: drafts` to send videos to your TikTok inbox instead and post them from the app; the log prints a caption to paste. |
| Anthropic (optional) | [console.anthropic.com](https://console.anthropic.com/) | `ANTHROPIC_API_KEY` → `.env`. Claude writes the hook line; without a key a keyword fallback is used. |

## Posting publicly without app reviews (Upload-Post)

[Upload-Post](https://www.upload-post.com) is already approved by TikTok and Google, so Claud can post
publicly to TikTok and YouTube Shorts right away (paid plan, about $16-24/month).

1. In the Upload-Post dashboard, create a profile and connect your TikTok and YouTube accounts to it.
2. Copy your API key into `.env` as `UPLOAD_POST_API_KEY=...`.
3. In `config.yaml`, set `platforms.uploadpost.enabled: true` and `profile:` to the profile's name.
   Turn `tiktok`/`youtube` off there so clips aren't sent twice.
4. `claud profiles` checks the key and lists your profiles; then `claud run`.

If your plan ever caps uploaded video minutes, set `monthly_minutes` (empty by default; Upload-Post's
FFmpeg-processing minutes don't count, since Claud edits videos itself): Claud adds up what it has sent
this month, spreads the allowance evenly over the month (`pace_evenly`), and holds clips back
for a later run instead of going over. `claud status` shows minutes used.

Each clip is uploaded once and Upload-Post publishes it to every platform in `platforms`. With
`queue: true` posts go into the time slots set in the dashboard instead of all at once. Results
show in the Upload-Post dashboard; `claud history` shows the request ID for each clip.

## Dashboard

```bash
claud dashboard
```

Opens a page in your browser (http://127.0.0.1:8787) to add or remove streamers, change clip
filters, posting and edit style, set the run times, pause/resume the schedule or start a run, and see
recent posts and the log. Leave the window open while you use it; Ctrl+C stops it. It only listens on
your own computer, edits `config.yaml` without losing its comments (the previous version is kept as
`config.yaml.bak`), and refuses values that wouldn't work. Schedule controls need Windows.

**Upload-Post** shows whether `UPLOAD_POST_API_KEY` is in `.env` (never the key itself). **Check
connection** lists your Upload-Post profiles and the accounts connected to each, warns if a platform
you post to isn't connected, and **Use** sets the profile Claud posts to. Connecting or removing accounts
happens on the Upload-Post site; the dashboard only reads.

**Streamers to clip** adds or removes streamers (with how they gave permission). In the Clipping rewards
panel, **Add streamer** on a campaign fills that form in for you to check and save.

**Edit config.yaml** shows the whole file for settings the form doesn't cover. Saving checks it first
(valid YAML, a config Claud can load, the same limits as the form) and refuses API keys or passwords:
those stay in `.env`, which the dashboard never reads. **Undo last save** puts `config.yaml.bak` back.

### Clipping rewards

The **Clipping rewards** panel lists live clipping campaigns (e.g. Content Rewards on Whop) with a large
pool left (`rewards.min_pool_usd`, $5,000 by default) and marks each one **Eligible** when it pays at least
`rewards.min_cpm_usd` per 1,000 views, accepts a platform Claud posts to, and is for a streamer on your
list. Otherwise it says why not. Claud doesn't join campaigns or submit links for you: do that on the
campaign page and follow its rules.

The campaign list is a file you save as `data/campaigns.json` (or set `rewards.file`); Claud never
fetches it online. JSON (a list of campaigns) or CSV both work, with columns such as `title`, `brand`,
`rewardPer1kUsd`, `totalBudgetUsd`, `budgetRemainingUsd`, `maxPayoutUsd`, `platforms`, `status`,
`campaignUrl`. For example:

```csv
title,brand,rewardPer1kUsd,budgetRemainingUsd,maxPayoutUsd,platforms,status,campaignUrl
CaseOh clipping,CaseOh,1.50,15000,500,"TikTok, YouTube",active,https://example.com/campaign
```

`claud rewards` prints the same list in the terminal.

## Usage

To upload by hand instead of through the APIs (no TikTok/YouTube keys needed), set
`platforms.manual.enabled: true` and turn the others off. Each run copies new videos into
`data/ready/` with a `.txt` of the caption to paste, e.g. into TikTok Studio
(tiktok.com/tiktokstudio), which can also schedule posts.


```bash
claud run --dry-run   # find + download + render, no upload (check data/out/)
claud run             # full pipeline once
claud loop --every 60 # run every hour
claud history         # what's been posted / failed
claud render in.mp4 out.mp4 --captions   # test the editor on a local file
```

On Windows, schedule a daily run with one command (output goes to `data\claud.log`):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\schedule_daily.ps1 -At 09:00
```

Or schedule with cron:

```
0 * * * * cd /path/to/claud && .venv/bin/claud run >> data/cron.log 2>&1
```

### Faster captions on an NVIDIA GPU

```bash
pip install -e '.[captions,gpu]'
```

This installs NVIDIA's CUDA libraries through pip, so Whisper runs on the GPU with no separate CUDA
install. Then `whisper_model: large-v3-turbo` gives the most accurate captions at good speed. Without
it, captions fall back to the CPU automatically. Rendering also uses the GPU encoder (NVENC) when
available (`render.encoder: auto`).

## Config highlights (`config.yaml`)

- `streamers[].permission` is **required**. Record how/when each streamer agreed.
- `selection`: lookback window, minimum views, maximum duration, posts per run.
- `selection.same_moment_window_s` (default 90): viewers often clip the same moment several times. Only
  the best-ranked clip of each moment is used, and never one whose moment was already posted. Clips
  starting within this many seconds of each other in the same stream count as one moment.
- `ranking`: which clips go first. Signals are scaled 0–1 and weighted: views per hour (velocity),
  total views, recency, length (15–60s scores best) and an energetic title. A clip taking off right now
  beats an older one with more total views.
- `content_filter`: skips clips whose titles mention NSFW content, doxxing, swatting or self-harm (whole words). Add your own with `extra_terms`.
- `hook`: a 4–8 word all-caps line in a white box for the first 3 seconds, written by Claude from the transcript.
  It goes at the top in the blur layout and just under the captions in the split layout, so it never covers the streamer's face.
- `render`: captions use Arial Black with a pop-in, up to 3 words / 18 characters at a time.
  `gameplay_mode: fit` shows the whole game frame on a blur under the facecam (`crop` zooms in),
  `divider` draws a line between the two, and `normalize_volume` levels loudness. Clips keep their
  own frame rate, up to 60 fps. Caption style, the GPU setup and fit mode come from streamclip.
- `render.layout`: `auto` (default: facecam on top when one is found, otherwise fit + blurred background),
  `blur`, `crop` (center crop, fills the screen) or `split`. A streamer can override it with their own `layout`.

### Gaming vs IRL clips

Each clip is labelled from its Twitch category (logged as `Stream type: irl (Just Chatting)`):

- **gaming** (any game): facecam on top and gameplay below if a facecam is found, else the full frame on a blur.
- **irl** (Just Chatting, IRL, Music, Talk Shows & Podcasts, Travel & Outdoors, ...): the person is the whole
  picture, so the clip is cropped full screen and centred on them (`face` layout), else the full frame on a blur.

Change the mapping with `render.layout_by_type`, add categories with `render.irl_categories`, or set
`layout:` on a streamer to override it for them.

### Facecam layout

With `layout: auto`, every clip is checked for a webcam overlay:

1. 16 frames are sampled across the clip and run through OpenCV's YuNet face detector (model bundled in `claud/models/`).
2. A face that stays in the same spot in most frames is a facecam. Faces in gameplay come and go,
   and a face that fills the frame is a full-screen camera stream, so neither counts.
3. The overlay's borders are where the picture changes from still (webcam) to moving (gameplay).
   A side with no visible border, such as a cam in a corner, is extended to the frame edge.

Found → the facecam goes on top, gameplay below, captions on the seam. Not found → the full clip is fitted over a
blurred copy of itself.

Check what it sees on any clip:

```bash
claud detect https://clips.twitch.tv/SomeClip --preview box.png   # prints the region, draws it on a frame
claud render clip.mp4 out.mp4                                       # auto layout, as the pipeline would do it
```

If detection gets a streamer wrong, pin the region in `config.yaml` as `facecam: [x, y, w, h]` (fractions of
the frame, the same numbers `claud detect` prints). Set `gameplay: [x, y, w, h]` to choose which part of
the frame fills the bottom half (default: the centre). `render.facecam_height` (default 0.35) sets how much of the
video the cam gets. Set `render.detect_facecam: false` to turn detection off.

## Credits

Clip ranking, the title filter, the hook overlay and TikTok drafts mode are adapted from
[coltonalmeida/twitch-clipper](https://github.com/coltonalmeida/twitch-clipper) (MIT). See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Tests

```bash
pytest
```

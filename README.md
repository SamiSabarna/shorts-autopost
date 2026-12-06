# shorts-autopost

**Post your short videos to YouTube Shorts, Instagram Reels, Facebook Reels and TikTok on a schedule: from a GitHub repository, for free, with your computer switched off.**

[![tests](https://github.com/SamiSabarna/shorts-autopost/actions/workflows/tests.yml/badge.svg)](https://github.com/SamiSabarna/shorts-autopost/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[العربية](README.ar.md) · [Setup guide](docs/setup.md) · [Configuration](docs/configuration.md) · [How it works](docs/architecture.md) · [Triggers](docs/triggers.md) · [Troubleshooting](docs/troubleshooting.md)

---

You queue a video from your computer with one command. A GitHub Actions workflow posts it at its time slot:
YouTube through the official YouTube Data API, and Instagram, Facebook and TikTok through
[Buffer](https://buffer.com)'s API. Then it writes the post ids back into the repository.
There is no server to run, no database and no paid plan. The whole publisher is one Python file that uses only the standard library.

It was extracted from the publisher behind two faceless short-video channels that post several times a day.
It has been in daily use since November 2026, and the docs include every problem we hit on the way
([troubleshooting](docs/troubleshooting.md)).

```text
$ python tools/manage.py add clip.mp4 --title "Small steps beat big steps" --caption "One idea a day. #habits"
2026-12-07 13:00 (Europe/London)  main       clip  -> youtube, instagram, facebook, tiktok
uploading clip ...
pushed: the publisher picks this up on its next run
```

## Features

- **Four platforms, one queue.** YouTube Shorts (official API, with your own OAuth app), and Instagram Reels, Facebook Reels and TikTok (through Buffer).
- **Runs in the cloud for free.** GitHub Actions, Releases and Pages do all the work; public repositories get unlimited Actions minutes.
- **Never posts twice.** The queue is committed after *each* platform succeeds, so a crash, a timeout or a re-run picks up exactly where it stopped.
- **Retries and alerts.** Failed platforms are retried on the next runs (3 attempts by default); you get an email from GitHub and, optionally, a push notification through [ntfy](https://ntfy.sh).
- **Daily time slots, any time zone.** Give each channel its posting times (`13:00, 17:00, 21:00`); new videos take the next free slot, or a fixed time with `--at`.
- **Several channels and languages.** For example, an English and an Arabic channel, each with its own platforms, accounts and slots.
- **Per-platform captions, custom YouTube thumbnails, a separate YouTube cut and the cover frame for Instagram/TikTok.** Each one is optional.
- **Safe by default.** Keys live only in encrypted GitHub secrets; the setup tool pipes them straight from Google or your keyboard into `gh secret set`.
- **Burst protection.** After an outage, overdue videos go out at most 2 per run, never all at once; `manage.py reslot` moves them to fresh slots instead.
- **Zero dependencies.** Python 3.10+ standard library and the GitHub CLI. 27 unit tests.

## How it works

```mermaid
flowchart LR
  subgraph PC["Your computer"]
    A["tools/manage.py add clip.mp4"]
  end
  subgraph GH["Your GitHub repository"]
    R[("Releases<br/>v-id: the video")]
    Q[("queue.json<br/>schedule + results")]
    W["Actions: publish<br/>every 15 min"]
    P["GitHub Pages<br/>/v/id.mp4 for 24 h"]
  end
  X["External trigger<br/>(optional, e.g. cron-job.org)"]
  YT["YouTube Shorts"]
  B["Buffer API"]
  IG["Instagram Reels"]
  FB["Facebook Reels"]
  TT["TikTok"]

  A -- upload --> R
  A -- add row, push --> Q
  X -. workflow_dispatch .-> W
  W -- read --> Q
  W -- download --> R
  W -- "YouTube Data API" --> YT
  W -- deploy --> P
  W -- "createPost(url)" --> B
  B -- fetch video --> P
  B --> IG & FB & TT
  W -- "commit post ids" --> Q
```

1. **You queue a video.** `manage.py add` uploads the file as a GitHub Release `v-<id>` and adds a row to `queue.json` with its time in UTC, its captions and its target platforms. Then it pushes.
2. **The workflow wakes up** every 15 minutes, or when your external scheduler calls it, and finds the rows that are due.
3. **YouTube:** it downloads the video from the release and uploads it with the YouTube Data API (resumable upload, your channel's refresh token).
4. **Instagram, Facebook, TikTok:** Buffer only takes videos from a public link, so the workflow first deploys the due video to the repository's own GitHub Pages site and then calls Buffer's `createPost` with that link.
5. **After every platform** it commits the post id to `queue.json`. A row is `posted` once every platform has an id. Two days later its release is deleted, and the video leaves the Pages site after 24 hours.

More detail, including the design decisions, is in [docs/architecture.md](docs/architecture.md).

## What you need

| | Cost | Used for |
|---|---|---|
| A **public** GitHub repository (from this template) | free | Actions, Releases, Pages |
| [GitHub CLI](https://cli.github.com) and Python 3.10+ on your computer | free | queueing videos, setting secrets |
| A Google Cloud project with **YouTube Data API v3** and an OAuth client (Desktop app) | free | posting to YouTube |
| A [Buffer](https://buffer.com) account with your Instagram / Facebook / TikTok connected | free plan: 3 channels | posting to the other three |
| *(optional)* [cron-job.org](https://cron-job.org) or any scheduler | free | posting on the minute |
| *(optional)* the [ntfy](https://ntfy.sh) app | free | phone alerts |

You only need what your channels use. A YouTube-only channel needs no Buffer, and an Instagram-only channel needs no Google Cloud.

> **Why public?** GitHub Pages on the free plan needs a public repository, and Buffer needs the public link that Pages provides.
> Public repositories also get unlimited Actions minutes. As a result, the *upcoming* videos and their captions can be seen by
> anyone who looks at your repository before they are posted. See [Limits](#limits-and-honest-caveats).

## Quick start

The full click-by-click walkthrough is in **[docs/setup.md](docs/setup.md)**. In short:

1. **Create your copy:** click **Use this template** on GitHub, make it **public**, then clone it.
2. **Turn on Pages:** *Settings → Pages → Source: GitHub Actions*. Fill in `site/index.html` and `site/privacy.html` (Google's consent screen links to them), push, and run the **pages** workflow once.
3. **Google Cloud:** create a project, enable **YouTube Data API v3**, configure the consent screen (External), **publish the app to production**, and create an **OAuth client → Desktop app**. Download its JSON.
4. **Buffer:** connect your Instagram (professional account), Facebook page and TikTok. Then create an API token under *Settings → API*.
5. **Edit `config.json`:** your time zone, channels, platforms and daily slots.
6. **Store the keys:**
   ```bash
   python tools/setup_secrets.py --client ~/Downloads/client_secret_XXXX.json
   ```
   It opens Google's sign-in for each YouTube channel, asks for the Buffer token (input is hidden), writes your Buffer channel ids into `config.json`, and runs the **check** workflow.
7. **Push** `config.json` and queue your first video:
   ```bash
   python tools/manage.py add my-first-short.mp4 --title "My first short" --caption "Hello! #shorts"
   ```
8. *(Recommended)* Add an **external trigger** so posts go out on time even when GitHub's scheduler is slow: [docs/triggers.md](docs/triggers.md).

## Everyday use

```bash
python tools/manage.py add clip.mp4 --title "Title" --caption "Caption #shorts"    # next free slot
python tools/manage.py add videos/                                                 # every .mp4 in a folder
python tools/manage.py add clip.mp4 --at "2026-12-24 18:30"                        # a fixed time (your time zone)
python tools/manage.py list                    # what is pending or failed
python tools/manage.py retry clip              # put a failed row back in the queue
python tools/manage.py remove clip             # drop a row and delete its video
python tools/manage.py reslot                  # after a pause: move overdue rows to fresh slots
python publish.py --post --dry-run             # exactly what would be posted right now, without posting
```

**Batch queueing with sidecar files.** Put the text next to each video and queue a whole folder at once:

```text
videos/
  habits.mp4
  habits.json          {"caption": "...", "youtube": {"title": "...", "tags": ["..."]}, "cover_ms": 1500}
  habits.jpg           optional custom YouTube thumbnail
  habits.youtube.mp4   optional different cut for YouTube only
```

See [examples/clip.json](examples/clip.json) and [docs/configuration.md](docs/configuration.md#sidecar-files).

## Repository layout

```text
publish.py                  the publisher (runs in GitHub Actions; also --status / --check / --dry-run locally)
config.json                 your channels, platforms, time slots and time zone
queue.json                  the schedule and the results (written by you and by the workflow)
tools/manage.py             queue videos, list, retry, remove, reslot
tools/setup_secrets.py      store the YouTube and Buffer keys as GitHub secrets; run the check
site/                       homepage and privacy policy for Google's consent screen (served by Pages)
.github/workflows/
  publish.yml               every 15 min: stage → deploy to Pages → post → commit
  check.yml                 verify secrets and connections; posts nothing
  pages.yml                 redeploy site/ when you edit it
  tests.yml                 unit tests
docs/                       setup, configuration, architecture, triggers, troubleshooting
tests/                      unit tests (python -m unittest discover -s tests)
```

## Limits and honest caveats

- **Visibility before posting.** In a public repository, queued videos (Releases) and captions (`queue.json`) are visible before they go live. Do not queue anything you would not post. A private repository works for YouTube-only channels; Buffer platforms need the public Pages link. Pages from private repositories needs a paid GitHub plan.
- **YouTube quota.** A Google Cloud project gets 10,000 units a day by default. Google's [quota calculator](https://developers.google.com/youtube/v3/determine_quota_cost) lists an upload at 1,600 units, which is about **6 uploads a day per project**, and that matches what we see. Google has been changing upload quotas, so check the calculator. Channels that share a project share its quota; you can ask Google for more.
- **Unverified Google app.** For your own channel you do not need Google's verification. You click through the "unverified app" warning once. Google's policy says uploads from unverified API projects *may* be restricted to private until the project passes an audit; ours were not, but if yours are, see [troubleshooting](docs/troubleshooting.md#uploads-come-out-private).
- **Testing vs production.** While the Google app is in *Testing*, refresh tokens expire after 7 days. Publish it to *In production* (unverified is fine).
- **GitHub's scheduler is best-effort.** Scheduled runs can start late or be skipped at busy times. The workflow catches up on the next run; an [external trigger](docs/triggers.md) makes it punctual.
- **Buffer's free plan** connects up to 3 channels per account, and Buffer's API is still evolving. If they change `createPost`, `buffer_input()` in `publish.py` is the one place to update.
- **File size.** Keep videos under ~95 MB so GitHub Pages can serve them to Buffer. Shorts are usually 5–40 MB.
- **Inactive repositories.** GitHub disables scheduled workflows in a public repository after 60 days without activity. The publisher's own commits keep the repository active, so this only matters if you stop posting for two months.

## FAQ

**Can I use only YouTube, or only Instagram?** Yes. List only the platforms you use in `config.json`. Secrets and checks follow the config.

**Several channels?** Add more entries under `channels`, each with its own platforms, slots, Buffer channel ids and YouTube token (`YT_REFRESH_TOKEN_<NAME>`). One Google Cloud project can serve several YouTube channels, within its shared quota.

**Why Buffer instead of the Instagram/TikTok APIs directly?** Posting through Meta's Graph API takes a developer app, a business portfolio and a long-lived token. TikTok's Content Posting API keeps posts private until your app passes TikTok's audit. Buffer's integrations are already approved on all three platforms, so posts go out public from day one, and its free plan covers three accounts.

**Why GitHub Releases for the videos?** They keep the git history small (no LFS), the workflow can download them with the built-in token, and they are deleted after posting.

**What happens if my computer is off?** Nothing changes. Once a video is queued (uploaded and pushed), everything else runs on GitHub.

**Can I post Stories, carousels or long videos?** Long videos work on YouTube (set `privacy`, `category_id`, a thumbnail). Stories and carousels are not supported yet; pull requests are welcome.

## Contributing

Issues and pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md); the short version: keep `publish.py` dependency-free, add a test, run `python -m unittest discover -s tests`.
Security issues: see [SECURITY.md](SECURITY.md).

## Disclaimer

This project is not affiliated with or endorsed by Google, YouTube, Meta, Instagram, Facebook, TikTok, Buffer or GitHub.
You are responsible for following each platform's terms and for having the rights to everything you post.

## License

[MIT](LICENSE) © 2026 Sami Sabarna

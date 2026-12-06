# Configuration reference

Four places hold everything: `config.json` (your channels), `queue.json` (the schedule and results), the video's GitHub Release, and the repository secrets.

- [config.json](#configjson)
- [queue.json rows](#queuejson-rows)
- [Sidecar files](#sidecar-files)
- [Release assets](#release-assets)
- [Secrets](#secrets)

## config.json

### Top level

| Key | Default | Meaning |
|---|---|---|
| `timezone` | `"UTC"` | Time zone of `slots`, of `--at` and of what `list` prints. An IANA name (`"America/New_York"`) or a fixed offset (`"+03:00"`). Queue times are always stored in UTC. |
| `max_posts_per_run` | `2` | At most this many due rows are posted per run. After an outage, overdue rows trickle out instead of arriving as a burst. |
| `max_attempts` | `3` | Failures allowed per platform before the row is marked `failed`. |
| `keep_staged_hours` | `24` | How long a posted video stays on GitHub Pages. Buffer, and TikTok in particular, can fetch the file some minutes after the post is created. |
| `delete_release_after_days` | `2` | The `v-<id>` release is deleted this many days after posting. Must be longer than `keep_staged_hours`. |
| `pages_base` | derived | Public base URL of your Pages site. Leave it out unless you use a custom domain. Derived as `https://<owner>.github.io/<repo>`. |
| `repo` | derived | `owner/name`. Only needed locally when the clone has no GitHub `origin` remote. In Actions it comes from `GITHUB_REPOSITORY`. |
| `channels` | required | One entry per channel; see below. |

### channels.&lt;name&gt;

The name (for example `main`, `en`, `ar`) may use letters, digits, `-` and `_`. It is what you pass to `--channel`, and it names the YouTube secret.

| Key | Required | Meaning |
|---|---|---|
| `name` | no | Display name, used only in messages. |
| `platforms` | yes | Any of `youtube`, `instagram`, `facebook`, `tiktok`. |
| `slots` | for automatic times | Daily posting times, `"HH:MM"` 24-hour, in `timezone`. Without slots you must give `--at`. |
| `cover_ms` | no | Default Instagram/TikTok cover frame, in milliseconds from the start (default `1000`). It must be inside the video, or Instagram shows the last frame. |
| `youtube.language` | no | `defaultLanguage` and `defaultAudioLanguage` (e.g. `"en"`, `"ar"`). |
| `youtube.category_id` | no | YouTube category id (default `"22"`, People & Blogs; `"27"` Education, `"24"` Entertainment, `"10"` Music). |
| `youtube.privacy` | no | `public` (default), `unlisted` or `private`. |
| `youtube.made_for_kids` | no | `false` by default. |
| `youtube.notify_subscribers` | no | `true` by default. |
| `youtube.token_secret` | no | Name of the refresh-token secret. Default `YT_REFRESH_TOKEN_<NAME>`, upper-cased, with other characters turned into `_`. |
| `buffer.instagram` / `.facebook` / `.tiktok` | for those platforms | Buffer channel ids. `tools/setup_secrets.py --buffer` lists them and fills them in. |

Example with two channels in two languages, each with its own Instagram account, and YouTube for one of them:

```json
{
  "timezone": "Europe/Berlin",
  "channels": {
    "en": {
      "platforms": ["instagram"],
      "slots": ["16:00", "20:00"],
      "buffer": {"instagram": "65f0c0ffee0000000000aaaa"}
    },
    "ar": {
      "platforms": ["youtube", "instagram"],
      "slots": ["13:00", "17:00", "21:00"],
      "youtube": {"language": "ar", "category_id": "27"},
      "buffer": {"instagram": "65f0c0ffee0000000000bbbb"}
    }
  }
}
```

## queue.json rows

`tools/manage.py` writes the rows for you; this is what they contain. Times are UTC, `YYYY-MM-DDTHH:MM`.

```json
{
  "id": "habits",
  "channel": "main",
  "publish_at_utc": "2026-12-07T13:00",
  "status": "pending",
  "platforms": ["youtube", "instagram"],
  "cover_ms": 1500,
  "meta": {
    "caption": "Small steps every day beat big steps once a year. #habits",
    "captions": {"tiktok": "TikTok-only caption #fyp"},
    "youtube": {"title": "Small steps beat big steps #shorts", "description": "…", "tags": ["habits"], "privacy": "public"}
  }
}
```

| Field | Written by | Meaning |
|---|---|---|
| `id` | you | Unique. Letters, digits, `.`, `_`, `-`; up to 100 characters. Also the release tag (`v-<id>`) and the Pages file name. |
| `channel` | you | A channel name from `config.json`. |
| `publish_at_utc` | you | When it is due. |
| `status` | both | `pending` → `posted`, or `failed` after `max_attempts` failures on one platform. |
| `platforms` | you, optional | A subset of the channel's platforms for this video only. |
| `cover_ms` | you, optional | Overrides the channel's cover frame. |
| `meta.caption` | you | Text for Instagram, Facebook and TikTok. It is also the YouTube title if there is none. |
| `meta.captions.<platform>` | you, optional | Text for one platform only. |
| `meta.youtube` | you | `title` (max 100 characters), `description`, `tags`, and optionally `privacy`, `category_id`, `language`, `made_for_kids`. `<` and `>` are removed, because YouTube rejects them. |
| `youtube_id`, `instagram_id`, `facebook_id`, `tiktok_id` | publisher | The YouTube video id, or `buffer:<post id>`. A platform with an id is never posted again. |
| `fails`, `last_error` | publisher | Failure count per platform and the last error. |
| `posted_at`, `release_deleted` | publisher | When the row was completed, and whether its release has been cleaned up. |

Editing `queue.json` by hand is fine; commit and push afterwards. To re-post a platform, delete its `*_id` and set `status` to `pending`.

## Sidecar files

`manage.py add clip.mp4` looks for these next to the video. Command-line options win over them.

| File | Meaning |
|---|---|
| `clip.json` | Any of: `caption`, `captions`, `youtube` (as in `meta` above), `at` (`"YYYY-MM-DD HH:MM"`, your time zone), `cover_ms`, `platforms`, `channel`, `id`. A ready-made `meta` object is accepted too. |
| `clip.jpg` / `clip.jpeg` / `clip.png` | Custom YouTube thumbnail (max 2 MB, 1280×720 recommended). The channel must be [phone-verified](https://www.youtube.com/verify); otherwise the video still posts and you get an alert that the thumbnail was not set. |
| `clip.youtube.mp4` | A different cut for YouTube only, for example a shorter version. |

Example: [examples/clip.json](../examples/clip.json).

## Release assets

Each queued video is a GitHub Release tagged `v-<id>`, with:

| Asset | Required | Used for |
|---|---|---|
| `<id>.mp4` | yes | every platform |
| `<id>.youtube.mp4` | no | YouTube instead of `<id>.mp4` |
| `<id>.jpg` or `<id>.png` | no | YouTube thumbnail |

You can create releases yourself (`gh release create v-myid myid.mp4`) and add the row by hand. `manage.py` does both.

## Secrets

*Settings → Secrets and variables → Actions → Repository secrets.* `tools/setup_secrets.py` sets them all.

| Secret | Needed when |
|---|---|
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET` | any channel posts to YouTube |
| `YT_REFRESH_TOKEN_<CHANNEL>` | that channel posts to YouTube |
| `BUFFER_TOKEN` | any channel posts to Instagram, Facebook or TikTok |
| `NTFY_TOPIC` | optional: a topic name, or a full URL of your own ntfy server |

To use two Google Cloud projects (for twice the YouTube quota), use two publisher repositories: the client secrets are shared by every channel in one repository.

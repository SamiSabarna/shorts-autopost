# Troubleshooting

Start with the **check** workflow (*Actions → check → Run workflow*, or `python tools/setup_secrets.py --check`). It tests every key and connection without posting. For a failed post, open the run in *Actions → publish*: the `post` job prints one `FAILED <id> <platform> (attempt n of 3): <reason>` line per failure, and `queue.json` keeps the last error in `last_error`.

Once the cause is fixed, a row that is still `pending` is retried by itself. A row marked `failed` needs `python tools/manage.py retry <id>`.

Everything below happened to us at least once.

---

## YouTube

### `invalid_grant` / "Token has been expired or revoked"
- The Google app is still in **Testing**, where refresh tokens expire after 7 days. Go to *Google Auth Platform → Audience → Publish app*, then reconnect: `python tools/setup_secrets.py --youtube <channel>`.
- Or you removed the app's access in your Google account, or changed the account's password. Reconnect the same way.

### "Google hasn't verified this app"
This is expected for your own, unverified app. Click **Advanced → Go to <app> (unsafe)**. You can use the app for your own channels without verification (Google caps unverified apps at 100 users).

### Uploads come out private
Google's policy says videos uploaded through an unverified API project created after July 2020 may be locked to private until the project passes a [YouTube API compliance audit](https://support.google.com/youtube/contact/yt_api_form). Our uploads were public from the first day, but if yours are locked, request the audit (it is free) and post as *unlisted* or *private* in the meantime.

### `quotaExceeded`
The project's daily quota is used up (about 6 uploads a day on the default quota). It resets at midnight Pacific time. Spread posts out, request more quota in Google Cloud, or split channels across two repositories with two Google projects.

### Thumbnail not set (403)
Custom thumbnails need a channel that is [phone-verified](https://www.youtube.com/verify). The video itself is posted; only the thumbnail is missing. Verify the channel and set it in YouTube Studio.

### The check says `no YouTube channel for this token`
The Google account you signed in with has no channel, or you picked the wrong brand account. Run `--youtube <channel>` again and pick the channel in Google's account list.

### `insufficientPermissions` in the check
The token was created without the `youtube.readonly` scope. Add both scopes in *Data access* and reconnect with `--youtube <channel>`.

## Buffer (Instagram, Facebook, TikTok)

### `... is not live (HTTP 404)` before posting to Buffer
- *Settings → Pages → Source* must be **GitHub Actions**, not "Deploy from a branch".
- The `deploy` job of the same run must be green. If it failed with *"Branch is not allowed to deploy to github-pages"*, open *Settings → Environments → github-pages* and allow your default branch.
- Files over ~100 MB may not be served. Compress the video.

### `Buffer 401` / `Unauthorized`
The token was revoked or pasted wrongly. Create a new one in Buffer and run `python tools/setup_secrets.py --buffer`.

### `... is not a connected instagram channel`
The id in `config.json` is a placeholder, or belongs to another Buffer account, or the account was disconnected in Buffer (for example after an Instagram password change). Reconnect it in Buffer, then run `--buffer` again to refresh the ids.

### The Instagram cover is the last frame of the video
`cover_ms` is past the end of the video. Instagram takes the cover from that moment; set it a little inside the video (for an 8-second clip, at most ~7500).

### A TikTok post stays "sending" for a few minutes
That is normal for TikTok through Buffer. This is why posted videos stay on Pages for `keep_staged_hours`.

### Instagram says the media is not supported
Use MP4 (H.264 video, AAC audio), 9:16, 3 seconds to 15 minutes, under 100 MB. 1080×1920 at 30 fps is the safe choice.

## GitHub

### Posts go out late, or a slot was skipped
GitHub's scheduler delays and sometimes drops scheduled runs. Add an external trigger ([triggers.md](triggers.md)). Check *Actions → publish* for runs around the slot time.

### `could not push queue.json`
- A branch protection rule or ruleset blocks pushes to the default branch. Allow GitHub Actions to push to it, or exempt `github-actions[bot]`.
- *Settings → Actions → General → Workflow permissions* is locked to read-only by an organization policy. The workflow asks for `contents: write`, and the organization must allow it.

### `gh: Not Found` when downloading the release
The release `v-<id>` does not exist: it was deleted, or the video was never uploaded. Upload it by hand with `gh release create v-<id> <id>.mp4`, or run `python tools/manage.py remove <id>` and add the video again.

### Scheduled runs stopped completely
GitHub disables schedules in public repositories after 60 days without activity. Re-enable the workflow in the Actions tab. An external trigger keeps working regardless.

### Many posts at once after a pause
The workflow found a backlog of overdue rows. They go out `max_posts_per_run` at a time; to spread them, disable the workflow, run `python tools/manage.py reslot`, and enable it again.

## Setup tool

### A secret is rejected, or works locally but not in Actions
On Windows, piping text can turn `\n` into `\r\n`. `setup_secrets.py` sends bytes and `publish.py` strips whitespace from secrets, but a key you paste by hand into the GitHub web form can still carry a stray space or newline. Set it again with the tool.

### `unknown time zone ... (ZoneInfoNotFoundError)`
Windows has no time zone database: `pip install tzdata`, or use an offset such as `"+02:00"` in `config.json`. An offset does not follow daylight saving time.

### The browser does not open for Google sign-in
Use `--no-browser`, open the printed link yourself, and finish on the same machine; Google redirects to `127.0.0.1` on the computer that runs the tool.

---

Still stuck? Open an issue with the failing run's log. Remove anything personal from it first; tokens are already masked as `***`.

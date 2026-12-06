# Changelog

## 1.0.0 (2026-12-06)

First public release. Generalised from two private publishers that have posted short videos several times a day since November 2026.

- Post to YouTube (YouTube Data API v3) and to Instagram, Facebook and TikTok (Buffer API) from GitHub Actions
- Queue in `queue.json`, committed after every successful platform, so nothing is posted twice
- Videos stored as GitHub Releases and served to Buffer through GitHub Pages
- Several channels per repository, daily slots in any time zone, per-platform captions, YouTube thumbnails and a separate YouTube cut
- `tools/manage.py`: add (single, folder, sidecar files), list, retry, remove, reslot
- `tools/setup_secrets.py`: OAuth (PKCE, loopback) for YouTube, Buffer token with automatic channel-id lookup, ntfy alerts, remote check
- Retries with a per-platform attempt limit, ntfy and GitHub alerts, bounded catch-up after outages
- Safe merging of `queue.json` when you and the workflow push at the same time
- Dry run, health check, 27 unit tests, no dependencies

# Setup guide

This takes about 30–45 minutes the first time, most of it in Google Cloud. You do it once; after that, posting a video is one command.

**Contents:**
[0. Before you start](#0-before-you-start) ·
[1. Your repository](#1-your-repository) ·
[2. GitHub Pages](#2-github-pages) ·
[3. config.json](#3-configjson) ·
[4. Google Cloud (YouTube)](#4-google-cloud-youtube) ·
[5. Buffer (Instagram, Facebook, TikTok)](#5-buffer-instagram-facebook-tiktok) ·
[6. Store the keys](#6-store-the-keys) ·
[7. Your first video](#7-your-first-video) ·
[8. Make it punctual](#8-make-it-punctual-recommended) ·
[9. Phone alerts](#9-phone-alerts-optional)

---

## 0. Before you start

On your computer:

- **Python 3.10 or newer**: `python --version`
- **git**
- **GitHub CLI** from [cli.github.com](https://cli.github.com), signed in: `gh auth login`. Choose HTTPS and allow it to act as git's credential helper.

On Windows, if you want IANA time zone names such as `Europe/Berlin`, also run `pip install tzdata`; otherwise use an offset such as `+03:00`.

Accounts (only the ones your channels use):

- a **YouTube channel** you own, for YouTube Shorts;
- an **Instagram professional account** (Business or Creator), a **Facebook Page** and/or a **TikTok account**, for the Buffer platforms.

## 1. Your repository

1. On this project's GitHub page click **Use this template → Create a new repository**.
2. Pick a name (for example `my-shorts-publisher`) and choose **Public**. GitHub Pages on the free plan needs a public repository, and public repositories get unlimited Actions minutes.
3. Clone it:
   ```bash
   gh repo clone <you>/my-shorts-publisher
   cd my-shorts-publisher
   ```

The workflows are active from the start. With an empty `queue.json` the scheduled run finds nothing to post and stops after a few seconds.

## 2. GitHub Pages

Buffer downloads each video from a public link, and Google's consent screen needs a homepage and a privacy policy. Both are served by GitHub Pages.

1. On GitHub: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
2. Edit `site/index.html` and `site/privacy.html`: replace every `[bracketed]` value (channel name, your name, contact email, date).
3. Push:
   ```bash
   git commit -am "Site: name and contact" && git push
   ```
   The push starts the **pages** workflow. You can also run it from **Actions → pages → Run workflow**.
4. After a minute, open `https://<you>.github.io/<repo>/` and `…/privacy.html`.

If your repository is named `<you>.github.io`, the site is at the root. With a custom domain, set `"pages_base": "https://your.domain"` in `config.json`.

## 3. config.json

Open `config.json` and describe your channels. A channel is one set of accounts that post the same videos:

```json
{
  "timezone": "Europe/London",
  "channels": {
    "main": {
      "name": "My channel",
      "platforms": ["youtube", "instagram", "facebook", "tiktok"],
      "slots": ["13:00", "17:00", "21:00"],
      "cover_ms": 1000,
      "youtube": {"language": "en", "category_id": "22", "privacy": "public"},
      "buffer": {"instagram": "PASTE_BUFFER_CHANNEL_ID", "facebook": "PASTE_BUFFER_CHANNEL_ID", "tiktok": "PASTE_BUFFER_CHANNEL_ID"}
    }
  }
}
```

- `timezone`: the zone your `slots` and `--at` times are in.
- `platforms`: remove the ones you do not use. If you remove all three Buffer platforms, you can skip steps 2 and 5.
- `slots`: daily posting times; a new video takes the next free one.
- Leave the Buffer ids as placeholders: step 6 fills them in for you.

All fields are described in [configuration.md](configuration.md).

## 4. Google Cloud (YouTube)

Skip this step if no channel posts to YouTube.

You create your *own* small Google app, which only you will use. It is free.

1. Open [console.cloud.google.com](https://console.cloud.google.com), sign in, and **create a project** (top bar → project picker → New project). Use one project per publisher repository.
2. **Enable the API:** *APIs & Services → Library*, search **YouTube Data API v3**, and click **Enable**.
3. **Consent screen:** open *Google Auth Platform* (or *APIs & Services → OAuth consent screen*) and click **Get started**:
   - **App name:** for example "My channel publisher". **User support email:** yours.
   - **Audience:** **External**.
   - **Contact information:** your email. Accept the policy and click **Create**.
4. **Branding:** add the **App home page** `https://<you>.github.io/<repo>/` and the **privacy policy** `https://<you>.github.io/<repo>/privacy.html`. If Google asks for an authorized domain, add `<you>.github.io`.
5. **Data access → Add or remove scopes:** add `.../auth/youtube.upload` and `.../auth/youtube.readonly`, then save.
6. **Audience → Publish app → In production.** This step matters: while the app is in *Testing*, Google's refresh tokens expire after 7 days and posting stops. You do **not** need to submit the app for verification to use it on your own channel.
7. **Clients → Create client → Application type: Desktop app**, then name it and click **Create**. **Download the JSON** (`client_secret_….json`). Keep it private and outside the repository; `.gitignore` already ignores `client_secret*.json` in case you drop it in.

When you sign in later, Google shows **"Google hasn't verified this app"**. That is expected for your own app: click **Advanced → Go to <app name> (unsafe)**.

## 5. Buffer (Instagram, Facebook, TikTok)

Skip this step if no channel posts to Instagram, Facebook or TikTok.

1. Create a free account at [buffer.com](https://buffer.com).
2. **Connect channels:** Instagram (it must be a *professional* account: Business or Creator), your Facebook **Page**, and TikTok. The free plan allows 3 channels per Buffer account. If you have more, use a second Buffer account and a second publisher repository.
3. **Create an API token:** *Settings → API* (Buffer's API may still be labelled beta). Copy the token. You paste it in the next step, never into a file.

## 6. Store the keys

```bash
python tools/setup_secrets.py --client ~/Downloads/client_secret_XXXX.json
```

For each channel that posts to YouTube, a browser opens. Sign in with the Google account that owns the channel, **pick the channel** (brand accounts are listed separately), and allow access. The tool then shows the channel's name and asks you to confirm it.

Then it asks for the **Buffer token** (typing is hidden), lists every channel connected to your Buffer account, and writes the right ids into `config.json`. If you have two accounts on the same platform, it asks which one belongs to which channel.

It saves these GitHub secrets, encrypted (*Settings → Secrets and variables → Actions*):

| Secret | What |
|---|---|
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET` | your Google OAuth client |
| `YT_REFRESH_TOKEN_<CHANNEL>` | one per channel that posts to YouTube, e.g. `YT_REFRESH_TOKEN_MAIN` |
| `BUFFER_TOKEN` | your Buffer API token |

Push the updated config, then run the check:

```bash
git commit -am "Buffer channel ids" && git push
python tools/setup_secrets.py --check
```

Every line should read `OK`:

```text
OK    repository: you/my-shorts-publisher
OK    Buffer token: 3 connected channel(s)
OK    Buffer main/instagram: mychannel
OK    Buffer main/facebook: My channel
OK    Buffer main/tiktok: mychannel
OK    YouTube main: My channel (YT_REFRESH_TOKEN_MAIN)
OK    GitHub Pages: https://you.github.io/my-shorts-publisher/
OK    queue rows: all valid
```

You can run the same check any time from **Actions → check → Run workflow**. It never posts anything.

Other options: `--youtube <channel>` reconnects one YouTube account, `--buffer` replaces the Buffer token, and `--no-browser` prints the Google link instead of opening it (for a remote machine).

## 7. Your first video

A YouTube Short is a vertical (9:16) video of up to 3 minutes; Instagram and Facebook reels and TikTok take the same file. Most shorts are 1080×1920 H.264/AAC MP4.

```bash
# see the plan first; nothing is uploaded
python tools/manage.py add hello.mp4 --title "Hello from my publisher" --caption "First automated post! #shorts" --dry-run

# queue it for real, a few minutes from now (your configured time zone)
python tools/manage.py add hello.mp4 --title "Hello from my publisher" --caption "First automated post! #shorts" --at "2026-12-07 13:00"
```

Then watch **Actions → publish**. Within 15 minutes after the slot you should see `stage`, `deploy` and `post` succeed, and `queue.json` gets commits such as `posted hello youtube` and `done hello`. Pull to see them locally (`git pull`); `python tools/manage.py list --all` shows the result.

To post right away, use **Actions → publish → Run workflow** once the time has passed.

## 8. Make it punctual (recommended)

GitHub starts scheduled workflows late at busy times and sometimes skips them. The workflow is built to catch up on the next run, but if posting *on the minute* matters to you, have a free external scheduler call the workflow at your slot times. This takes 5 minutes: [triggers.md](triggers.md).

## 9. Phone alerts (optional)

Failures already send you GitHub's "Run failed" email. For a push notification as well:

```bash
python tools/setup_secrets.py --ntfy
```

Install the [ntfy](https://ntfy.sh) app and subscribe to the topic it prints. Treat the topic like a password, because anyone who knows it can read your alerts. You can also point it at your own ntfy server by entering a full URL.

---

**Next:** [configuration.md](configuration.md) for every option, [troubleshooting.md](troubleshooting.md) if something is red.

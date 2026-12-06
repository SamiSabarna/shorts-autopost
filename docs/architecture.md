# How it works

shorts-autopost is a small state machine that lives in a git repository. GitHub Actions is the computer, GitHub Releases is the video storage, GitHub Pages is the public file host, and `queue.json` is the database.

## One run of the publish workflow

```mermaid
sequenceDiagram
    autonumber
    participant S as Scheduler (GitHub cron / external)
    participant St as job: stage
    participant D as job: deploy
    participant P as job: post
    participant R as Releases
    participant Pg as GitHub Pages
    participant Y as YouTube Data API
    participant B as Buffer API
    participant Q as queue.json (git)

    S->>St: start publish.yml
    St->>Q: publish.py --due (pending rows whose time has come)
    alt a due row needs Instagram / Facebook / TikTok
        St->>R: download the due videos (+ those posted in the last 24 h)
        St->>D: _site/ = site/ + v/<id>.mp4
        D->>Pg: actions/deploy-pages
    end
    St->>P: due ids
    loop each due row (max_posts_per_run)
        P->>R: download v-<id>
        P->>Y: resumable upload (+ thumbnail)
        P->>Q: commit "posted <id> youtube" + push
        P->>Pg: HEAD /v/<id>.mp4 until live
        P->>B: createPost(shareNow, video url) per platform
        P->>Q: commit "posted <id> instagram" + push (one per platform)
        P->>Q: commit "done <id>"
    end
    P->>R: delete releases of rows posted > 2 days ago
```

The three jobs are split because GitHub Pages can only be deployed by its own `deploy-pages` job in the `github-pages` environment. `stage` decides whether a deploy is needed at all: a YouTube-only post skips Pages completely.

## A row's life

```mermaid
stateDiagram-v2
    [*] --> pending: manage.py add
    pending --> pending: a platform succeeded\n(its *_id is saved)
    pending --> pending: a platform failed\n(fails[p] += 1, retried next run)
    pending --> posted: every platform has an id
    pending --> failed: fails[p] reached max_attempts
    failed --> pending: manage.py retry
    posted --> [*]: release deleted after 2 days
```

## Design decisions

**Commit after every platform, not after every row.** The most expensive failure in a publisher is a double post. Each platform's id is committed and pushed the moment that platform succeeds. If a run dies halfway (a timeout, a runner crash, GitHub cancelling it), the next run sees exactly which platforms are done and only posts the rest.

**`queue.json` in git, not a database.** It costs nothing, every change is versioned and reviewable, you can fix a mistake by editing a file, and the git log doubles as an audit trail (`posted habits youtube`, `fail habits tiktok`, …).

**Concurrent edits.** You add videos from your computer while the workflow may be committing results. Both sides handle a rejected push the same way: fetch the other side's `queue.json`, re-apply only the rows *this* side changed (`merge_rows`), and push again. Rows are independent, so this never loses work. Runs of the workflow itself never overlap: all publishing workflows share the concurrency group `publish`.

**Videos in Releases, not in git.** A year of shorts would make the repository gigabytes large. Release assets are outside the git history, the workflow downloads them with its built-in token, and they are deleted two days after posting.

**Why GitHub Pages for Buffer.** Buffer's API takes a video *URL*, not an upload. Release download links redirect to short-lived signed URLs and are served as binary attachments, which media fetchers handle badly. A Pages URL is a plain, stable `video/mp4` link on a CDN. The site is rebuilt on every deploy with only the due videos and those posted in the last `keep_staged_hours`, so nothing lingers.

**Waiting for Pages.** After a deploy the CDN can take a short time to serve the new file. Before calling Buffer, the post job polls `HEAD /v/<id>.mp4` until it answers 200 with the exact file size. Without this, Buffer sometimes fetches a 404 and the post fails.

**One upload method per platform family.** YouTube uses the official API directly, because it is free, needs no middleman, and lets you post publicly from your own app. Instagram, Facebook and TikTok go through Buffer, because their direct APIs need an app review or audit before posts can be public. All Buffer-specific code is in two functions (`buffer_input`, `buffer_post`), so swapping in another posting service is a contained change.

**Bounded catch-up.** A run posts at most `max_posts_per_run` rows. If the publisher was off for a day, the backlog goes out over several runs instead of as twelve posts in one minute, which platforms and audiences both dislike. `manage.py reslot` is the clean alternative.

**No dependencies.** `publish.py` uses only the Python standard library (`urllib`, `json`, `subprocess`) and the `gh` CLI that GitHub's runners already have. There is nothing to install, nothing to pin and no supply chain to audit beyond GitHub's own actions.

## Security model

- **Secrets** are GitHub Actions secrets: encrypted at rest and masked in logs. `tools/setup_secrets.py` pipes each value from Google's OAuth response or your hidden keyboard input straight into `gh secret set`, so it is never printed or written to disk.
- The **post** and **check** jobs receive the repository's secrets as one JSON value (`toJSON(secrets)`), so channels can be added without editing workflows. Keep only this publisher's secrets in this repository.
- **YouTube access** uses OAuth with PKCE and a loopback redirect, which is Google's recommended flow for desktop apps. The token can upload videos and read the channel's name, nothing else. You can revoke it at [myaccount.google.com/permissions](https://myaccount.google.com/permissions).
- The **external trigger** uses a fine-grained token limited to *Actions: read and write* on this one repository. It can start workflows; it cannot read secrets or change code.
- **Pull requests from forks** never receive secrets: no workflow here runs on `pull_request_target`.
- The workflow token's permissions are declared per workflow (`contents: write` only where `queue.json` is committed).

## Files at a glance

| File | Runs where | Job |
|---|---|---|
| `publish.py` | GitHub Actions (and locally for `--status`, `--check`, `--dry-run`) | everything that posts |
| `tools/manage.py` | your computer | upload videos as releases, edit and push `queue.json` |
| `tools/setup_secrets.py` | your computer | OAuth sign-in, Buffer token, secrets, check |
| `.github/workflows/publish.yml` | GitHub | stage → deploy → post |
| `.github/workflows/check.yml` | GitHub | read-only health check |
| `.github/workflows/pages.yml` | GitHub | redeploy `site/` |

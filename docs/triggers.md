# Making posts punctual: triggers

The publish workflow has two ways to start:

1. **GitHub's own schedule**: `cron: "7,22,37,52 * * * *"`, every 15 minutes. Free and built in, but *best effort*.
2. **`workflow_dispatch`**: any outside scheduler can call GitHub's API to start it at an exact time.

## Why GitHub's schedule is not enough

GitHub queues scheduled workflows and starts them when it has capacity. In practice:

- runs often start **5–30 minutes late**, especially at the top of the hour, when everyone's crons fire;
- at busy times some scheduled runs are **dropped completely**. While building this project we saw every run in a whole hour skipped.

Nothing is lost, because the next run that does start posts everything overdue (`max_posts_per_run` at a time). But if your 17:00 post should go out at 17:00, add an external trigger. The two triggers work well together: the external one is punctual, and GitHub's schedule is the fallback.

The schedule fires at :07, :22, :37 and :52 on purpose, away from the crowded :00. If you want fewer runs, change the cron line to only your slot hours, for example `"7,22,37,52 12,16,20 * * *"`. Cron times are in **UTC**.

## External trigger with cron-job.org (free)

### 1. Create a fine-grained token

GitHub → your avatar → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**:

- **Repository access:** *Only select repositories* → your publisher repository.
- **Permissions → Repository permissions → Actions: Read and write**. Nothing else.
- **Expiration:** your choice. When the token expires, the trigger stops (GitHub's own schedule keeps working), so note the date.

Copy the token.

### 2. Create the job

At [cron-job.org](https://cron-job.org), create a free account and add a **cron job**:

- **URL:** `https://api.github.com/repos/<owner>/<repo>/actions/workflows/publish.yml/dispatches`
- **Schedule:** a few minutes after each slot, in your time zone (cron-job.org lets you choose it). For slots at 13:00, 17:00 and 21:00, run at `3,23` minutes past `13,17,21`. The second call 20 minutes later is a safety net.
- **Advanced → Request method:** `POST`
- **Headers:**
  ```text
  Authorization: Bearer <your fine-grained token>
  Accept: application/vnd.github+json
  X-GitHub-Api-Version: 2022-11-28
  Content-Type: application/json
  ```
- **Request body:** `{"ref":"main"}`

GitHub answers **204 No Content** when the run was started. Check **Actions → publish**: runs started this way show *workflow_dispatch* as the event.

If you post many times a day, simply call it every 15 minutes: a run with nothing due finishes in seconds.

## Any other scheduler

Anything that can send an HTTP POST works: a cron line on a home server, a Raspberry Pi, n8n, a cloud function. With curl:

```bash
curl -fsS -X POST \
  -H "Authorization: Bearer $GITHUB_TRIGGER_TOKEN" \
  -H "Accept: application/vnd.github+json" \
  -H "X-GitHub-Api-Version: 2022-11-28" \
  https://api.github.com/repos/<owner>/<repo>/actions/workflows/publish.yml/dispatches \
  -d '{"ref":"main"}'
```

or with the GitHub CLI: `gh workflow run publish.yml -R <owner>/<repo>`.

## Pausing and resuming

- **Pause:** **Actions → publish → ⋯ → Disable workflow** (or `gh workflow disable publish.yml`), and pause the external job too.
- **Resume:** first run `python tools/manage.py reslot`, so that pending rows whose time passed during the pause move to fresh future slots. Then enable the workflow again. If you skip the reslot, the overdue rows go out at `max_posts_per_run` per run until the queue has caught up.

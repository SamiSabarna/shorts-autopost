#!/usr/bin/env python3
"""Manage the posting queue from your computer: add videos, list them, retry, remove and re-slot.

    python tools/manage.py add clip.mp4 --channel main --title "Title" --caption "Caption #shorts"
    python tools/manage.py add videos/ --channel main             # every .mp4 in the folder (see "Sidecar files")
    python tools/manage.py add clip.mp4 --at "2026-12-24 18:30"    # a fixed time, in config.json's time zone
    python tools/manage.py list [--all]
    python tools/manage.py retry ID [--at "YYYY-MM-DD HH:MM"]
    python tools/manage.py remove ID
    python tools/manage.py reslot [--channel main] [--start YYYY-MM-DD] [--all]

Without --at a video takes its channel's next free daily slot (config.json "slots").
Every change first pulls, then commits and pushes queue.json, so the cloud publisher sees it on its next run.
Add --dry-run to see the plan without changing anything, or --no-push to commit locally only.

Sidecar files, next to clip.mp4 (all optional):
    clip.json           {"caption": "...", "captions": {"tiktok": "..."}, "youtube": {"title": "...", "description": "...",
                         "tags": ["..."], "privacy": "public"}, "at": "2026-12-24 18:30", "cover_ms": 1500,
                         "platforms": ["youtube", "instagram"], "channel": "main", "id": "my-id"}
    clip.jpg / clip.png custom YouTube thumbnail (the channel must be phone-verified)
    clip.youtube.mp4    a different cut for YouTube only (for example a shorter one)
Command-line options override the sidecar.
"""
import argparse
import glob
import json
import re
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import publish as core  # noqa: E402

DRY = NO_PUSH = False


# ------------------------------------------------------------------ git and gh
def git(*args, check=True):
    return core.run(["git", *args], cwd=ROOT, check=check)


def gh(*args, check=True, tries=3):
    """gh with a retry on network hiccups (large uploads sometimes time out)."""
    for i in range(tries):
        r = core.run(["gh", *args], cwd=ROOT, check=False)
        err = (r.stderr + r.stdout).lower()
        if r.returncode == 0 or not any(w in err for w in ("timeout", "connection", "reset by peer", "eof")):
            break
        time.sleep(5 * (i + 1))
    if check and r.returncode:
        sys.exit(f"error: gh {' '.join(args[:3])}: {(r.stderr or r.stdout).strip()[-400:]}")
    return r


def pull():
    if DRY or NO_PUSH:
        return
    r = git("pull", "-q", "--rebase", "--autostash", check=False)
    if r.returncode:
        sys.exit(f"error: git pull failed, so queue.json may be out of date:\n{(r.stderr or r.stdout).strip()[-400:]}")


def commit_and_push(q, touched, msg):
    """Commit queue.json and push it. If the publisher pushed in the meantime, rebuild this change on its queue."""
    core.save_queue(q)
    git("add", "queue.json")
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        print("queue.json unchanged")
        return
    git("commit", "-q", "-m", msg)
    if NO_PUSH:
        print("committed locally; push it when you are ready (git push)")
        return
    for _ in range(4):
        if git("push", "-q", check=False).returncode == 0:
            print("pushed: the publisher picks this up on its next run")
            return
        git("reset", "-q", "--soft", "HEAD~1")
        git("reset", "-q", "HEAD", "--", "queue.json")
        git("checkout", "--", "queue.json")
        pull()
        mine = {r["id"]: r for r in q if r.get("id") in touched}
        removed = touched - set(mine)
        q[:] = core.merge_rows([r for r in core.load_queue() if r.get("id") not in removed], mine)
        core.save_queue(q)
        git("add", "queue.json")
        git("commit", "-q", "-m", msg)
        time.sleep(2)
    sys.exit("error: could not push queue.json; check `git status`, then push it yourself")


# ------------------------------------------------------------------ time slots
def parse_at(value, tz):
    """'YYYY-MM-DD HH:MM' (or with a T) in the configured time zone -> UTC stamp."""
    value = value.strip().replace("T", " ")
    try:
        local = datetime.strptime(value, "%Y-%m-%d %H:%M")
    except ValueError:
        sys.exit(f"error: time {value!r} is not 'YYYY-MM-DD HH:MM'")
    return core.stamp(local.replace(tzinfo=tz))


def next_slots(cfg, channel, taken, start=None, now=None):
    """Yield free UTC stamps from the channel's daily local slots, from `start` (a local date) on, never in the past."""
    tz = core.parse_tz(cfg["timezone"])
    times = sorted(cfg["channels"][channel].get("slots") or [])
    if not times:
        sys.exit(f"error: channel {channel!r} has no \"slots\" in config.json; give a time with --at")
    now_stamp = core.stamp(now or core.now_utc())
    day = start or (now or core.now_utc()).astimezone(tz).date()
    for _ in range(3660):
        for hm in times:
            h, m = map(int, hm.split(":"))
            s = core.stamp(datetime(day.year, day.month, day.day, h, m, tzinfo=tz))
            if s > now_stamp and s not in taken:
                taken.add(s)
                yield s
        day += timedelta(days=1)


def taken_slots(q, channel, exclude=()):
    return {r["publish_at_utc"] for r in q if r.get("channel") == channel and r.get("id") not in exclude
            and r.get("status") != "failed"}


# ------------------------------------------------------------------ commands
def slug(name):
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    return s[:100] or "video"


def expand(paths):
    out = []
    for p in paths:
        matches = glob.glob(p) if any(c in p for c in "*?[") else [p]
        for m in matches:
            m = Path(m)
            if m.is_dir():
                out += sorted(x for x in m.glob("*.mp4") if not x.name.lower().endswith(".youtube.mp4"))
            else:
                out.append(m)
    return out


def sibling(video, *suffixes):
    return next((video.with_name(video.stem + s) for s in suffixes if video.with_name(video.stem + s).exists()), None)


def build_meta(side, a):
    meta = dict(side.get("meta") or {})
    for k in ("caption", "captions", "youtube"):
        if k in side and k not in meta:
            meta[k] = side[k]
    if a.caption:
        meta["caption"] = a.caption
    y = dict(meta.get("youtube") or {})
    if a.title:
        y["title"] = a.title
    if a.description:
        y["description"] = a.description
    if a.tags:
        y["tags"] = [t.strip() for t in a.tags.split(",") if t.strip()]
    if a.privacy:
        y["privacy"] = a.privacy
    if y:
        meta["youtube"] = y
    return meta


def upload_release(repo, vid, files, when):
    """Upload the files as release v-<id>, each renamed to the name the publisher looks for."""
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for src, name in files:
            dst = Path(tmp) / name
            shutil.copyfile(src, dst)
            paths.append(str(dst))
        if gh("release", "view", f"v-{vid}", "-R", repo, check=False).returncode == 0:
            gh("release", "upload", f"v-{vid}", *paths, "-R", repo, "--clobber")
        else:
            gh("release", "create", f"v-{vid}", *paths, "-R", repo, "--title", vid,
               "--notes", f"Queued by shorts-autopost for {when} UTC. Deleted automatically after it is posted.")


def cmd_add(cfg, a):
    pull()
    q = core.load_queue()
    tz = core.parse_tz(cfg["timezone"])
    videos = expand(a.videos)
    if not videos:
        sys.exit("error: no .mp4 files found")
    if a.id and len(videos) > 1:
        sys.exit("error: --id works with one video at a time")
    known, free, plan = {r.get("id") for r in q}, {}, []
    start = date.fromisoformat(a.start) if a.start else None
    for v in videos:
        if not v.is_file():
            sys.exit(f"error: no such file: {v}")
        if v.suffix.lower() != ".mp4":
            sys.exit(f"error: {v} is not an .mp4 file")
        side_file = v.with_suffix(".json")
        side = json.loads(side_file.read_text(encoding="utf-8")) if side_file.exists() else {}
        vid = a.id or side.get("id") or slug(v.stem)
        if not core.ID_RE.fullmatch(vid):
            sys.exit(f"error: id {vid!r}: use letters, digits, '.', '_' and '-' (max 100), starting with a letter or digit")
        if vid in known:
            sys.exit(f"error: {vid!r} is already in the queue (use --id to give it another id)")
        known.add(vid)
        channel = a.channel or side.get("channel") or (next(iter(cfg["channels"])) if len(cfg["channels"]) == 1 else None)
        if not channel:
            sys.exit(f"error: say which channel with --channel ({', '.join(cfg['channels'])})")
        if channel not in cfg["channels"]:
            sys.exit(f"error: unknown channel {channel!r} (config.json has: {', '.join(cfg['channels'])})")
        if a.at or side.get("at"):
            when = parse_at(a.at or side["at"], tz)
        else:
            if channel not in free:
                free[channel] = next_slots(cfg, channel, taken_slots(q, channel), start)
            when = next(free[channel])
        row = {"id": vid, "channel": channel, "publish_at_utc": when, "status": "pending", "meta": build_meta(side, a)}
        plats = a.platforms.split(",") if a.platforms else side.get("platforms")
        if plats:
            bad = [p for p in plats if p not in cfg["channels"][channel]["platforms"]]
            if bad:
                sys.exit(f"error: {vid}: {bad} not in channel {channel!r}'s platforms {cfg['channels'][channel]['platforms']}")
            row["platforms"] = plats
        cover = a.cover_ms or side.get("cover_ms")
        if cover:
            row["cover_ms"] = int(cover)
        thumb = Path(a.thumbnail) if a.thumbnail else sibling(v, ".jpg", ".jpeg", ".png")
        cut = Path(a.youtube_cut) if a.youtube_cut else sibling(v, ".youtube.mp4")
        files = [(v, f"{vid}.mp4")]
        if cut:
            files.append((cut, f"{vid}.youtube.mp4"))
        if thumb:
            files.append((thumb, f"{vid}{thumb.suffix.lower()}"))
        warn = []
        todo = core.missing(cfg, row)
        if "youtube" in todo and not (row["meta"].get("youtube") or {}).get("title"):
            warn.append("no YouTube title (the caption or the id is used)")
        if any(p in core.BUFFER_PLATFORMS for p in todo) and not row["meta"].get("caption"):
            warn.append("no caption")
        if v.stat().st_size > 95 * 1024 * 1024 and any(p in core.BUFFER_PLATFORMS for p in todo):
            warn.append("over 95 MB: GitHub Pages may not serve it to Buffer")
        plan.append((row, files, warn))

    for row, files, warn in plan:
        extra = " + " + ", ".join(n for _, n in files[1:]) if len(files) > 1 else ""
        print(f"{core.to_local(row['publish_at_utc'], tz)} ({cfg['timezone']})  {row['channel']:<10} {row['id']}"
              f"  -> {', '.join(core.missing(cfg, row))}{extra}")
        for w in warn:
            print(f"    note: {w}")
    if DRY:
        print("\n(dry run: nothing uploaded or queued)")
        return
    repo = core.detect_repo(cfg)
    for row, files, _ in plan:
        print(f"uploading {row['id']} ...")
        upload_release(repo, row["id"], files, row["publish_at_utc"])
        q.append(row)
    commit_and_push(q, {r["id"] for r, _, _ in plan}, f"queue {len(plan)} video(s)")


def find(q, vid):
    r = next((x for x in q if x.get("id") == vid), None)
    if not r:
        sys.exit(f"error: no row {vid!r} in queue.json")
    return r


def cmd_list(cfg, a):
    if not a.no_pull:
        pull()
    print("\n".join(core.status_lines(cfg, core.load_queue(), show_all=a.all)))


def cmd_retry(cfg, a):
    pull()
    q = core.load_queue()
    r = find(q, a.id)
    if r.get("status") == "posted":
        sys.exit(f"error: {a.id} is already posted")
    r["status"], r["fails"] = "pending", {}
    r.pop("last_error", None)
    if a.at:
        r["publish_at_utc"] = parse_at(a.at, core.parse_tz(cfg["timezone"]))
    print(f"{a.id}: pending again at {core.to_local(r['publish_at_utc'], core.parse_tz(cfg['timezone']))} "
          f"(if that time has passed, it goes out on the next run)")
    if not DRY:
        commit_and_push(q, {a.id}, f"retry {a.id}")


def cmd_remove(cfg, a):
    pull()
    q = core.load_queue()
    r = find(q, a.id)
    if r.get("status") == "posted" and not a.force:
        sys.exit(f"error: {a.id} is already posted; add --force to drop it from the queue anyway")
    print(f"removing {a.id} and its release v-{a.id}")
    if DRY:
        return
    gh("release", "delete", f"v-{a.id}", "-R", core.detect_repo(cfg), "-y", "--cleanup-tag", check=False)
    q.remove(r)
    commit_and_push(q, {a.id}, f"remove {a.id}")


def cmd_reslot(cfg, a):
    """Move overdue pending rows (with --all: every pending row) to the next free slots, keeping their order.
    Run it after a pause, before turning publishing back on; otherwise the overdue rows go out on the next runs,
    max_posts_per_run at a time."""
    if a.channel and a.channel not in cfg["channels"]:
        sys.exit(f"error: unknown channel {a.channel!r} ({', '.join(cfg['channels'])})")
    pull()
    q = core.load_queue()
    tz = core.parse_tz(cfg["timezone"])
    start = date.fromisoformat(a.start) if a.start else None
    now = core.stamp(core.now_utc())
    changed = set()
    for channel in ([a.channel] if a.channel else list(cfg["channels"])):
        rows = sorted((r for r in q if r.get("status") == "pending" and r.get("channel") == channel
                       and (a.all or r["publish_at_utc"] <= now)), key=lambda r: r["publish_at_utc"])
        if not rows:
            continue
        free = next_slots(cfg, channel, taken_slots(q, channel, exclude={r["id"] for r in rows}), start)
        for r in rows:
            new = next(free)
            if new != r["publish_at_utc"]:
                print(f"{r['id']}: {core.to_local(r['publish_at_utc'], tz)} -> {core.to_local(new, tz)}")
                r["publish_at_utc"] = new
                changed.add(r["id"])
    if not changed:
        print("nothing to change")
    elif not DRY:
        commit_and_push(q, changed, f"reslot {len(changed)} video(s)")


def main(argv=None):
    global DRY, NO_PUSH
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dry-run", action="store_true", help="show the plan; change nothing")
    common.add_argument("--no-push", action="store_true", help="commit locally, do not pull or push")
    ap = argparse.ArgumentParser(description="Manage the shorts-autopost queue.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", parents=[common], help="queue videos")
    p.add_argument("videos", nargs="+", help=".mp4 files, folders or patterns")
    p.add_argument("--channel", help="channel name from config.json (optional when there is only one)")
    p.add_argument("--at", help="'YYYY-MM-DD HH:MM' in config.json's time zone (default: next free slot)")
    p.add_argument("--start", help="with no --at: first day to look for free slots (YYYY-MM-DD)")
    p.add_argument("--id", help="row id (default: from the file name)")
    p.add_argument("--title", help="YouTube title")
    p.add_argument("--description", help="YouTube description")
    p.add_argument("--tags", help="YouTube tags, comma-separated")
    p.add_argument("--privacy", choices=["public", "unlisted", "private"], help="YouTube privacy")
    p.add_argument("--caption", help="caption for Instagram, Facebook and TikTok")
    p.add_argument("--platforms", help="only these platforms, comma-separated (default: the channel's)")
    p.add_argument("--cover-ms", type=int, help="Instagram/TikTok cover frame, in ms from the start")
    p.add_argument("--thumbnail", help="YouTube thumbnail image (default: clip.jpg/.png next to the video)")
    p.add_argument("--youtube-cut", help="a different video file for YouTube only")

    p = sub.add_parser("list", parents=[common], help="show pending and failed rows")
    p.add_argument("--all", action="store_true", help="also show posted rows")
    p.add_argument("--no-pull", action="store_true", help="do not git pull first")

    p = sub.add_parser("retry", parents=[common], help="put a failed row back in the queue")
    p.add_argument("id")
    p.add_argument("--at", help="new time, 'YYYY-MM-DD HH:MM'")

    p = sub.add_parser("remove", parents=[common], help="drop a row and delete its video")
    p.add_argument("id")
    p.add_argument("--force", action="store_true", help="also for a posted row")

    p = sub.add_parser("reslot", parents=[common], help="move overdue pending rows to the next free slots")
    p.add_argument("--channel")
    p.add_argument("--all", action="store_true", help="re-slot every pending row, not only overdue ones")
    p.add_argument("--start", help="first day (YYYY-MM-DD, default today)")

    a = ap.parse_args(argv)
    DRY, NO_PUSH = a.dry_run, a.no_push
    try:
        cfg = core.load_config()
        {"add": cmd_add, "list": cmd_list, "retry": cmd_retry, "remove": cmd_remove, "reslot": cmd_reslot}[a.cmd](cfg, a)
    except (core.ConfigError, RuntimeError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()

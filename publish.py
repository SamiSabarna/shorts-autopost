#!/usr/bin/env python3
"""shorts-autopost: post queued short videos to YouTube, Instagram, Facebook and TikTok from GitHub Actions.

The workflows in .github/workflows run this file on a schedule, so your computer can be off when posts go out.
It needs only the Python standard library and the GitHub CLI (`gh`, preinstalled on GitHub's runners).

    python publish.py --status              # summary of the queue (works locally, needs no secrets)
    python publish.py --post --dry-run      # what would be posted right now; calls no API, changes nothing
    python publish.py --check               # verify secrets, Buffer and YouTube channels, Pages and the queue
    python publish.py --due                 # (workflow) print due=<ids> and pages=<true|false>
    python publish.py --stage [--ids a,b]   # (workflow) build _site/: site/ plus the videos Buffer must fetch
    python publish.py --post  [--ids a,b]   # (workflow) post the due rows

How a post goes out
  YouTube                       YouTube Data API v3 resumable upload, with the channel's own OAuth refresh token.
  Instagram, Facebook, TikTok   Buffer's GraphQL API (createPost, shareNow). Buffer downloads the video from a
                                public URL, so the workflow first deploys the due videos to this repo's GitHub Pages.

queue.json holds the schedule and the results. After every platform that succeeds it is committed and pushed at
once, so a crash or a re-run never posts the same video twice. Videos wait as GitHub Releases tagged v-<id>.
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

__version__ = "1.0.0"

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "config.json"
QUEUE_FILE = HERE / "queue.json"
SITE_SRC = HERE / "site"
SITE_OUT = HERE / "_site"
WORK = HERE / "_work"

PLATFORMS = ("youtube", "instagram", "facebook", "tiktok")
BUFFER_PLATFORMS = ("instagram", "facebook", "tiktok")
TIME_FMT = "%Y-%m-%dT%H:%M"  # queue times are UTC, minute precision, and sort correctly as text
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
DEFAULTS = {
    "timezone": "UTC",               # time zone of the slots and of what you type (IANA name or +HH:MM)
    "max_posts_per_run": 2,          # overdue rows go out at most this many per run, never in one burst
    "max_attempts": 3,               # after this many failures on one platform the row is marked failed
    "keep_staged_hours": 24,         # a posted video stays on Pages this long (Buffer/TikTok may fetch late)
    "delete_release_after_days": 2,  # the v-<id> release is deleted this long after the row is posted
    "pages_base": "",                # public URL of this repo's Pages site; empty = derived from the repo name
}
BUFFER_API = "https://api.buffer.com"
CREATE_POST = ("mutation CreatePost($input: CreatePostInput!) { createPost(input: $input) { "
               "... on PostActionSuccess { post { id status } } ... on MutationError { message } } }")
USER_AGENT = f"shorts-autopost/{__version__}"

TOUCHED = set()  # ids of rows this run changed; re-applied on top of a newer queue.json if a push is rejected

for _stream in (sys.stdout, sys.stderr):  # captions in any script print safely on any console
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class ConfigError(Exception):
    """config.json or queue.json cannot be used as written."""


# ------------------------------------------------------------------ small helpers
def run(cmd, cwd=HERE, check=True):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise RuntimeError(f"{cmd[0]} is not installed or not on PATH") from None
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed: {(r.stderr or r.stdout).strip()[-400:]}")
    return r


def http(url, data=None, headers=None, method=None, timeout=120):
    """urllib wrapper: returns (status, lower-cased headers, body) and never raises on an HTTP error status."""
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, **(headers or {})}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def text(body, limit=300):
    return body[:limit].decode("utf-8", "replace") if isinstance(body, bytes) else str(body)[:limit]


def now_utc():
    return datetime.now(timezone.utc)


def stamp(dt):
    return dt.astimezone(timezone.utc).strftime(TIME_FMT)


def parse_tz(name):
    """'UTC', a fixed offset such as '+03:00' / '-05:30', or an IANA name such as 'Europe/Berlin'."""
    name = (name or "UTC").strip()
    if name.upper() in ("UTC", "Z", "GMT"):
        return timezone.utc
    m = re.fullmatch(r"([+-])(\d{1,2}):?(\d{2})", name)
    if m:
        delta = timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        return timezone(delta if m.group(1) == "+" else -delta)
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception as e:
        raise ConfigError(f"unknown time zone {name!r} ({type(e).__name__}). Use an IANA name such as "
                          "'Europe/Berlin' (on Windows run: pip install tzdata) or an offset such as '+03:00'.") from None


def to_local(utc_text, tz):
    return datetime.strptime(utc_text, TIME_FMT).replace(tzinfo=timezone.utc).astimezone(tz).strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------------ config and queue
def load_config(path=CONFIG_FILE):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read {Path(path).name}: {e}") from None
    cfg = {**DEFAULTS, **raw}
    problems = validate_config(cfg)
    if problems:
        raise ConfigError("config.json:\n  - " + "\n  - ".join(problems))
    return cfg


def validate_config(cfg):
    out = []
    chans = cfg.get("channels")
    if not isinstance(chans, dict) or not chans:
        return ["'channels' must define at least one channel"]
    for key, ch in chans.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            out.append(f"channel name {key!r}: use only letters, digits, '-' and '_'")
        plats = ch.get("platforms") or []
        if not plats:
            out.append(f"{key}: 'platforms' is empty")
        for p in plats:
            if p not in PLATFORMS:
                out.append(f"{key}: unknown platform {p!r} (use {', '.join(PLATFORMS)})")
            elif p in BUFFER_PLATFORMS and not (ch.get("buffer") or {}).get(p):
                out.append(f"{key}: {p} needs its Buffer channel id in channels.{key}.buffer.{p}")
        for s in ch.get("slots") or []:
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(s)):
                out.append(f"{key}: slot {s!r} is not HH:MM (24-hour clock)")
    for k in ("max_posts_per_run", "max_attempts", "keep_staged_hours", "delete_release_after_days"):
        if isinstance(cfg.get(k), bool) or not isinstance(cfg.get(k), (int, float)) or cfg[k] <= 0:
            out.append(f"{k} must be a positive number")
    if not out and cfg["delete_release_after_days"] * 24 <= cfg["keep_staged_hours"]:
        out.append("delete_release_after_days must be longer than keep_staged_hours")
    try:
        parse_tz(cfg.get("timezone"))
    except ConfigError as e:
        out.append(str(e))
    return out


def load_queue(path=QUEUE_FILE):
    try:
        q = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read {Path(path).name}: {e}") from None
    if not isinstance(q, list):
        raise ConfigError("queue.json must be a JSON list")
    return q


def save_queue(q, path=QUEUE_FILE):
    q.sort(key=lambda r: (r.get("publish_at_utc", ""), r.get("id", "")))
    Path(path).write_text(json.dumps(q, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def channel_of(cfg, row):
    ch = cfg["channels"].get(row.get("channel"))
    if ch is None:
        raise ConfigError(f"row {row.get('id')!r}: channel {row.get('channel')!r} is not in config.json")
    return ch


def platforms_of(cfg, row):
    return row.get("platforms") or channel_of(cfg, row)["platforms"]


def missing(cfg, row):
    """The platforms this row still has to be posted to."""
    return [p for p in platforms_of(cfg, row) if not row.get(f"{p}_id")]


def uses_buffer(cfg, row, only_missing=False):
    try:
        plats = missing(cfg, row) if only_missing else platforms_of(cfg, row)
    except ConfigError:
        return False
    return any(p in BUFFER_PLATFORMS for p in plats)


def due_rows(cfg, q, now, ids=None):
    """Pending rows whose time has come, oldest first, at most max_posts_per_run of them."""
    t = stamp(now)
    rows = [r for r in q if r.get("status") == "pending" and r.get("publish_at_utc", "~") <= t and missing(cfg, r)]
    if ids is not None:
        rows = [r for r in rows if r.get("id") in ids]
    return sorted(rows, key=lambda r: r["publish_at_utc"])[: int(cfg["max_posts_per_run"])]


def parse_ids(value):
    return None if value is None else {x.strip() for x in value.split(",") if x.strip()}


def merge_rows(remote, mine):
    """Rows of a newer queue.json with this run's rows (mine: id -> row) put back on top of them."""
    seen = {r.get("id") for r in remote}
    return [mine.get(r.get("id"), r) for r in remote] + [r for i, r in mine.items() if i not in seen]


def persist(q, msg):
    """Save queue.json; inside GitHub Actions also commit and push it right away."""
    save_queue(q)
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    branch = os.environ.get("GITHUB_REF_NAME") or run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    for attempt in range(5):
        run(["git", "add", "queue.json"])
        if run(["git", "diff", "--cached", "--quiet"], check=False).returncode == 0:
            return
        run(["git", "commit", "-q", "-m", msg])
        if run(["git", "push", "-q", "origin", f"HEAD:refs/heads/{branch}"], check=False).returncode == 0:
            return
        # Someone pushed meanwhile (usually you, adding videos): take that queue.json and re-apply this run's rows.
        run(["git", "fetch", "-q", "origin", branch])
        run(["git", "reset", "-q", "--hard", "FETCH_HEAD"])
        mine = {r["id"]: r for r in q if r.get("id") in TOUCHED}
        q[:] = merge_rows(load_queue(), mine)
        save_queue(q)
        time.sleep(2 + 3 * attempt)
    raise RuntimeError("could not push queue.json after 5 attempts")


# ------------------------------------------------------------------ repository, secrets, content
def detect_repo(cfg=None):
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    if cfg and cfg.get("repo"):
        return cfg["repo"]
    try:
        url = run(["git", "remote", "get-url", "origin"], check=False).stdout.strip()
    except RuntimeError:
        url = ""
    m = re.search(r"github\.com[:/]+([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    raise ConfigError('cannot tell which GitHub repository this is; add "repo": "owner/name" to config.json')


def pages_base(cfg, repo):
    if cfg.get("pages_base"):
        return cfg["pages_base"].rstrip("/")
    owner, name = repo.split("/", 1)
    host = f"{owner.lower()}.github.io"
    return f"https://{host}" if name.lower() == host else f"https://{host}/{name}"


def video_url(cfg, repo, vid):
    return f"{pages_base(cfg, repo)}/v/{vid}.mp4"


def secret(name):
    """A secret from the environment, or from SECRETS_JSON (the workflows pass toJSON(secrets) there)."""
    value = os.environ.get(name)
    if not value:
        try:
            value = json.loads(os.environ.get("SECRETS_JSON") or "{}").get(name)
        except ValueError:
            value = None
    return value.strip() if value else None  # a value pasted on Windows may end in \r\n


def yt_secret_name(key, ch):
    return (ch.get("youtube") or {}).get("token_secret") or "YT_REFRESH_TOKEN_" + re.sub(r"[^A-Z0-9]", "_", key.upper())


def caption(row, plat):
    meta = row.get("meta") or {}
    return ((meta.get("captions") or {}).get(plat) or meta.get("caption")
            or (meta.get("youtube") or {}).get("title") or "")


def cover_ms(cfg, row):
    return int(row.get("cover_ms") or channel_of(cfg, row).get("cover_ms") or 1000)


def youtube_body(cfg, row):
    """The videos.insert body. YouTube refuses '<' and '>' in titles and descriptions, so they are dropped."""
    ch = channel_of(cfg, row).get("youtube") or {}
    y = (row.get("meta") or {}).get("youtube") or {}
    title = re.sub(r"[<>]", "", y.get("title") or caption(row, "youtube") or row["id"]).strip()[:100]
    snippet = {"title": title, "description": re.sub(r"[<>]", "", y.get("description") or "")[:5000],
               "tags": list(y.get("tags") or []), "categoryId": str(y.get("category_id") or ch.get("category_id") or "22")}
    lang = y.get("language") or ch.get("language")
    if lang:
        snippet["defaultLanguage"] = snippet["defaultAudioLanguage"] = lang
    status = {"privacyStatus": y.get("privacy") or ch.get("privacy") or "public",
              "selfDeclaredMadeForKids": bool(y.get("made_for_kids", ch.get("made_for_kids", False)))}
    return {"snippet": snippet, "status": status}


def buffer_input(cfg, row, plat, url):
    """The createPost input for one Buffer platform: a reel on Instagram and Facebook, a video on TikTok."""
    video = {"url": url}
    if plat in ("instagram", "tiktok"):
        video["metadata"] = {"thumbnailOffset": cover_ms(cfg, row)}  # the cover frame, in ms from the start
    inp = {"channelId": channel_of(cfg, row)["buffer"][plat], "schedulingType": "automatic", "mode": "shareNow",
           "assets": [{"video": video}], "text": caption(row, plat)}
    if plat == "instagram":
        inp["metadata"] = {"instagram": {"type": "reel", "shouldShareToFeed": True}}
    elif plat == "facebook":
        inp["metadata"] = {"facebook": {"type": "reel"}}
    return inp


# ------------------------------------------------------------------ YouTube
def yt_token(token_secret):
    values = {"YT_CLIENT_ID": secret("YT_CLIENT_ID"), "YT_CLIENT_SECRET": secret("YT_CLIENT_SECRET"),
              token_secret: secret(token_secret)}
    absent = [k for k, v in values.items() if not v]
    if absent:
        raise RuntimeError("missing secret(s): " + ", ".join(absent))
    body = urllib.parse.urlencode({"client_id": values["YT_CLIENT_ID"], "client_secret": values["YT_CLIENT_SECRET"],
                                   "refresh_token": values[token_secret], "grant_type": "refresh_token"}).encode()
    st, _, b = http("https://oauth2.googleapis.com/token", body,
                    {"Content-Type": "application/x-www-form-urlencoded"}, "POST", 30)
    if st != 200:
        hint = ""
        if b"invalid_grant" in b:
            hint = (" -- the token was revoked or expired. If the Google app is still in 'Testing', tokens expire "
                    "after 7 days: publish the app, then run tools/setup_secrets.py --youtube <channel> again.")
        raise RuntimeError(f"YouTube token refresh failed ({st}): {text(b, 200)}{hint}")
    return json.loads(b)["access_token"]


def yt_upload(cfg, row, mp4, token):
    notify = "true" if (channel_of(cfg, row).get("youtube") or {}).get("notify_subscribers", True) else "false"
    size = mp4.stat().st_size
    st, h, b = http("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
                    f"&notifySubscribers={notify}",
                    json.dumps(youtube_body(cfg, row), ensure_ascii=False).encode("utf-8"),
                    {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)}, "POST", 60)
    if st != 200 or "location" not in h:
        raise RuntimeError(f"YouTube upload start failed ({st}): {text(b)}")
    with mp4.open("rb") as f:  # streamed, so long videos do not need to fit in memory
        st, _, b = http(h["location"], f, {"Authorization": f"Bearer {token}", "Content-Type": "video/mp4",
                                           "Content-Length": str(size)}, "PUT", 1800)
    if st not in (200, 201):
        raise RuntimeError(f"YouTube upload failed ({st}): {text(b)}")
    return json.loads(b)["id"]


def yt_thumbnail(video_id, image, token):
    """Custom thumbnail (JPG/PNG, at most 2 MB). YouTube answers 403 until the channel is phone-verified."""
    ctype = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
    st, _, b = http(f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={video_id}&uploadType=media",
                    image.read_bytes(), {"Authorization": f"Bearer {token}", "Content-Type": ctype}, "POST", 120)
    if st != 200:
        raise RuntimeError(f"thumbnail {st}: {text(b)}")


def yt_channel_title(token):
    st, _, b = http("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
                    headers={"Authorization": f"Bearer {token}"}, timeout=30)
    items = json.loads(b or b"{}").get("items", []) if st == 200 else []
    if not items:
        raise RuntimeError(f"no YouTube channel for this token (HTTP {st}): {text(b, 200)}")
    return items[0]["snippet"]["title"]


# ------------------------------------------------------------------ Buffer (Instagram, Facebook, TikTok)
def buffer(query, variables=None, token=None):
    token = token or secret("BUFFER_TOKEN")
    if not token:
        raise RuntimeError("missing secret BUFFER_TOKEN")
    st, _, b = http(BUFFER_API, json.dumps({"query": query, "variables": variables or {}}).encode(),
                    {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, "POST", 120)
    try:
        d = json.loads(b or b"{}")
    except ValueError:
        d = {"body": text(b, 200)}
    if st != 200 or d.get("errors"):
        raise RuntimeError(f"Buffer {st}: {str(d)[:300]}")
    return d["data"]


def buffer_channels(token=None):
    """Every channel connected to the Buffer account: [{id, name, service}]."""
    orgs = buffer("query { account { organizations { id } } }", token=token)["account"]["organizations"]
    out = []
    for o in orgs:
        out += buffer("query($i: ChannelsInput!) { channels(input: $i) { id name service } }",
                      {"i": {"organizationId": o["id"]}}, token=token)["channels"]
    return out


def buffer_post(cfg, row, plat, url):
    out = buffer(CREATE_POST, {"input": buffer_input(cfg, row, plat, url)})["createPost"]
    post_id = (out.get("post") or {}).get("id")
    if not post_id:
        raise RuntimeError(out.get("message") or str(out))
    return "buffer:" + post_id


# ------------------------------------------------------------------ videos (GitHub Releases and Pages)
def download_assets(repo, vid):
    """Release v-<id>: <id>.mp4 (required), <id>.youtube.mp4 (optional YouTube cut), <id>.jpg|.png (optional thumbnail)."""
    d = WORK / vid
    if not (d.exists() and any(d.glob("*.mp4"))):
        d.mkdir(parents=True, exist_ok=True)
        run(["gh", "release", "download", f"v-{vid}", "-R", repo, "-D", str(d), "--clobber"])
    files = {p.name.lower(): p for p in d.iterdir() if p.is_file()}
    cut = files.get(f"{vid}.youtube.mp4".lower())
    video = files.get(f"{vid}.mp4".lower()) or next(
        (p for n, p in sorted(files.items()) if n.endswith(".mp4") and p != cut), None)
    if not video:
        raise RuntimeError(f"release v-{vid} has no .mp4 file")
    thumb = next((files[n] for n in (f"{vid}.jpg".lower(), f"{vid}.jpeg".lower(), f"{vid}.png".lower()) if n in files), None)
    return {"video": video, "youtube": cut or video, "thumbnail": thumb}


def wait_live(url, size, limit=480):
    """A fresh Pages deploy can take a minute or two before the CDN serves the new file."""
    t0 = time.time()
    while True:
        st, h, _ = http(url, method="HEAD", timeout=30)
        if st == 200 and int(h.get("content-length") or -1) == size:
            return url
        if time.time() - t0 > limit:
            raise RuntimeError(f"{url} is not live (HTTP {st}). Is GitHub Pages on, with source 'GitHub Actions'?")
        time.sleep(10)


# ------------------------------------------------------------------ alerts
def _escape(s, prop=False):
    s = str(s).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return s.replace(":", "%3A").replace(",", "%2C") if prop else s


def alert(title, body):
    """Mark the problem in the Actions log and, if NTFY_TOPIC is set, push it to your phone through ntfy."""
    print(f"::error title={_escape(title, True)}::{_escape(body)}")
    topic = secret("NTFY_TOPIC")
    if not topic:
        return
    url = topic if topic.startswith("http") else f"https://ntfy.sh/{urllib.parse.quote(topic)}"
    try:
        encoded = "=?UTF-8?B?" + base64.b64encode(title.encode("utf-8")).decode() + "?="
        http(url, body.encode("utf-8"), {"Title": encoded, "Tags": "warning", "Priority": "high"}, "POST", 20)
    except Exception as e:
        print("alert not sent:", e)


# ------------------------------------------------------------------ commands
def cmd_due(cfg, args):
    rows = due_rows(cfg, load_queue(), now_utc())
    print("due=" + ",".join(r["id"] for r in rows))
    print("pages=" + ("true" if any(uses_buffer(cfg, r, only_missing=True) for r in rows) else "false"))


def cmd_stage(cfg, args):
    """Build _site/: the static pages in site/ plus every video Buffer may still need to fetch."""
    q, now, repo = load_queue(), now_utc(), detect_repo(cfg)
    if SITE_OUT.exists():
        shutil.rmtree(SITE_OUT)
    shutil.copytree(SITE_SRC, SITE_OUT)
    (SITE_OUT / "v").mkdir(exist_ok=True)
    since = stamp(now - timedelta(hours=cfg["keep_staged_hours"]))
    keep = [r for r in due_rows(cfg, q, now, parse_ids(args.ids)) if uses_buffer(cfg, r, only_missing=True)]
    ids = {r["id"] for r in keep}
    keep += [r for r in q if r.get("status") == "posted" and r.get("posted_at", "") >= since
             and r.get("id") not in ids and uses_buffer(cfg, r)]
    for r in keep:
        try:
            shutil.copyfile(download_assets(repo, r["id"])["video"], SITE_OUT / "v" / f"{r['id']}.mp4")
            print("staged", r["id"])
        except Exception as e:
            print(f"could not stage {r['id']}: {e}")


def post_row(cfg, q, r, repo):
    """Post one row to every platform it still misses. Returns the number of failures."""
    vid, ch, fails, failures = r["id"], channel_of(cfg, r), r.setdefault("fails", {}), 0
    print(f"posting {vid} ({r['channel']}, due {r['publish_at_utc']}Z) to {', '.join(missing(cfg, r))}")

    def failed(plat, err, notify=True):
        nonlocal failures
        failures += 1
        fails[plat] = fails.get(plat, 0) + 1
        r["last_error"] = f"{plat}: {str(err)[:300]}"
        print(f"FAILED {vid} {plat} (attempt {fails[plat]} of {cfg['max_attempts']}): {err}")
        if fails[plat] >= cfg["max_attempts"]:
            r["status"] = "failed"
        if notify:
            alert(f"{vid}: {plat} failed", f"attempt {fails[plat]} of {cfg['max_attempts']}: {str(err)[:200]}")
        persist(q, f"fail {vid} {plat}")

    try:
        assets = download_assets(repo, vid)
    except Exception as e:
        failed("download", e)
        return failures

    if "youtube" in missing(cfg, r):
        try:
            token = yt_token(yt_secret_name(r["channel"], ch))
            r["youtube_id"] = yt_upload(cfg, r, assets["youtube"], token)
            print(f"youtube: https://youtu.be/{r['youtube_id']}")
            persist(q, f"posted {vid} youtube")
            if assets["thumbnail"]:
                try:
                    yt_thumbnail(r["youtube_id"], assets["thumbnail"], token)
                    print("youtube thumbnail set")
                except Exception as e:  # the video is up; only the thumbnail is missing
                    alert(f"{vid}: thumbnail not set", str(e)[:200])
        except Exception as e:
            failed("youtube", e)

    rest = [p for p in missing(cfg, r) if p in BUFFER_PLATFORMS]
    if rest and r["status"] == "pending":
        try:
            url = wait_live(video_url(cfg, repo, vid), assets["video"].stat().st_size)
        except Exception as e:
            for i, p in enumerate(rest):
                failed(p, e, notify=i == 0)
            return failures
        for p in rest:
            try:
                r[f"{p}_id"] = buffer_post(cfg, r, p, url)
                print(f"{p}: {r[f'{p}_id']}")
                persist(q, f"posted {vid} {p}")
            except Exception as e:
                failed(p, e)

    if r["status"] == "pending" and not missing(cfg, r):
        r["status"], r["posted_at"] = "posted", stamp(now_utc())
        r.pop("last_error", None)
        persist(q, f"done {vid}")
    return failures


def cleanup_releases(cfg, q, repo, now):
    """Videos posted more than delete_release_after_days ago are not needed any more."""
    cutoff = stamp(now - timedelta(days=cfg["delete_release_after_days"]))
    old = [r for r in q if r.get("status") == "posted" and r.get("posted_at", "~") < cutoff and not r.get("release_deleted")]
    for r in old:
        run(["gh", "release", "delete", f"v-{r['id']}", "-R", repo, "-y", "--cleanup-tag"], check=False)
        r["release_deleted"] = True
        TOUCHED.add(r["id"])
    if old:
        persist(q, f"clean up {len(old)} posted video(s)")


def dry_run(cfg, q, rows):
    try:
        repo = detect_repo(cfg)
    except ConfigError:
        repo = "OWNER/REPO"
    if not rows:
        pending = sorted((r for r in q if r.get("status") == "pending"), key=lambda r: r.get("publish_at_utc", ""))
        if pending:
            tz = parse_tz(cfg["timezone"])
            print(f"next: {pending[0]['id']} at {to_local(pending[0]['publish_at_utc'], tz)} ({cfg['timezone']})")
    for r in rows:
        print(f"\n[dry run] {r['id']} ({r['channel']}, due {r['publish_at_utc']}Z)")
        for p in missing(cfg, r):
            payload = youtube_body(cfg, r) if p == "youtube" else buffer_input(cfg, r, p, video_url(cfg, repo, r["id"]))
            print(f"  {p}: {json.dumps(payload, ensure_ascii=False)}")
    print("\nnothing was posted (dry run)")


def cmd_post(cfg, args):
    q, now = load_queue(), now_utc()
    rows = due_rows(cfg, q, now, parse_ids(args.ids))
    if not rows:
        print(f"{stamp(now)}Z nothing due ({sum(r.get('status') == 'pending' for r in q)} pending)")
    if args.dry_run:
        return dry_run(cfg, q, rows)
    repo = detect_repo(cfg)
    TOUCHED.update(r["id"] for r in rows)
    failures = sum(post_row(cfg, q, r, repo) for r in rows)
    cleanup_releases(cfg, q, repo, now)
    if failures:
        sys.exit(f"{failures} post(s) failed; see the FAILED lines above. "
                 f"Each one is retried on the next run, up to {cfg['max_attempts']} attempts.")


def cmd_check(cfg, args):
    ok = True

    def report(good, label, detail=""):
        nonlocal ok
        ok = ok and bool(good)
        print(f"{'OK  ' if good else 'FAIL'}  {label}{': ' + detail if detail else ''}")

    q = load_queue()
    try:
        repo = detect_repo(cfg)
        report(True, "repository", repo)
    except ConfigError as e:
        repo = None
        report(False, "repository", str(e))

    buffer_used = [(k, p, ch["buffer"][p]) for k, ch in cfg["channels"].items() for p in ch["platforms"] if p in BUFFER_PLATFORMS]
    if buffer_used:
        try:
            have = {c["id"]: c for c in buffer_channels()}
            report(True, "Buffer token", f"{len(have)} connected channel(s)")
            for key, plat, cid in buffer_used:
                c = have.get(cid)
                good = bool(c) and c.get("service") == plat
                report(good, f"Buffer {key}/{plat}", c["name"] if good else
                       f"{cid!r} is not a connected {plat} channel. Run: python tools/setup_secrets.py --buffer")
        except Exception as e:
            report(False, "Buffer", str(e))

    for key, ch in cfg["channels"].items():
        if "youtube" in ch["platforms"]:
            name = yt_secret_name(key, ch)
            try:
                report(True, f"YouTube {key}", f"{yt_channel_title(yt_token(name))} ({name})")
            except Exception as e:
                report(False, f"YouTube {key}", str(e))

    if buffer_used and repo:
        base = pages_base(cfg, repo)
        st, _, _ = http(base + "/", timeout=30)
        report(st == 200, "GitHub Pages", base + "/" if st == 200 else
               f"{base}/ answered HTTP {st}. Settings > Pages > Source must be 'GitHub Actions'; then run the 'pages' workflow.")

    bad = []
    for r in q:
        try:
            channel_of(cfg, r)
        except ConfigError as e:
            bad.append(str(e))
    report(not bad, "queue rows", "all valid" if not bad else "; ".join(bad[:5]))

    pending = [r for r in q if r.get("status") == "pending"]
    if repo and pending:
        try:
            out = run(["gh", "release", "list", "-R", repo, "-L", "1000", "--json", "tagName"]).stdout
            tags = {x["tagName"] for x in json.loads(out or "[]")}
            lost = [r["id"] for r in pending if f"v-{r['id']}" not in tags]
            report(not lost, "videos of pending rows", "all uploaded" if not lost else "no release v-<id> for: " + ", ".join(lost[:10]))
        except Exception as e:
            print(f"skip  videos of pending rows: {e}")

    tz = parse_tz(cfg["timezone"])
    nxt = min((r["publish_at_utc"] for r in pending), default=None)
    failed = [r for r in q if r.get("status") == "failed"]
    print(f"\nqueue: {len(pending)} pending (next {to_local(nxt, tz) + ' ' + cfg['timezone'] if nxt else '-'}), "
          f"{sum(r.get('status') == 'posted' for r in q)} posted, {len(failed)} failed")
    for r in failed:
        print(f"  failed {r['id']}: {r.get('last_error', '')}  (fix it, then: python tools/manage.py retry {r['id']})")
    print("\nall checks passed" if ok else "\nsome checks FAILED (see above)")
    sys.exit(0 if ok else 1)


def status_lines(cfg, q, show_all=False):
    tz = parse_tz(cfg["timezone"])
    rows = q if show_all else [r for r in q if r.get("status") in ("pending", "failed")]
    rows = sorted(rows, key=lambda r: r.get("publish_at_utc", ""))
    head = f"time ({cfg['timezone']})"
    w = max(16, len(head))
    lines = [f"{head:<{w}}  {'status':<8} {'channel':<12} {'id':<32} still to post"]
    for r in rows:
        try:
            todo = ", ".join(missing(cfg, r)) or "-"
        except ConfigError:
            todo = "(unknown channel)"
        when = to_local(r["publish_at_utc"], tz) if r.get("publish_at_utc") else "?"
        lines.append(f"{when:<{w}}  {r.get('status', '?'):<8} {str(r.get('channel')):<12} {r.get('id', '?'):<32} {todo}")
    counts = {s: sum(r.get("status") == s for r in q) for s in ("pending", "posted", "failed")}
    lines.append(f"\n{counts['pending']} pending, {counts['posted']} posted, {counts['failed']} failed")
    return lines


def cmd_status(cfg, args):
    print("\n".join(status_lines(cfg, load_queue(), show_all=False)))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Post queued short videos. See the top of publish.py for details.")
    g = ap.add_mutually_exclusive_group(required=True)
    for flag, helptext in (("--status", "summary of the queue"), ("--check", "verify secrets and connections"),
                           ("--post", "post the due rows"), ("--due", "print due ids (workflow)"),
                           ("--stage", "build _site/ for GitHub Pages (workflow)")):
        g.add_argument(flag, action="store_true", help=helptext)
    ap.add_argument("--ids", help="comma-separated row ids (the workflow passes on what --due printed)")
    ap.add_argument("--dry-run", action="store_true", help="with --post: show what would be posted; no API calls")
    ap.add_argument("--version", action="version", version=__version__)
    a = ap.parse_args(argv)
    commands = {"status": cmd_status, "check": cmd_check, "post": cmd_post, "due": cmd_due, "stage": cmd_stage}
    try:
        cfg = load_config()
        commands[next(k for k in commands if getattr(a, k))](cfg, a)
    except ConfigError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()

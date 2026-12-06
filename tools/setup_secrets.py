#!/usr/bin/env python3
"""Store the publisher's keys as encrypted GitHub Actions secrets. Run it yourself in a terminal.

    python tools/setup_secrets.py --client client_secret.json   # first time: Google client, every YouTube channel, Buffer
    python tools/setup_secrets.py --youtube main                # (re)connect the YouTube account of one channel
    python tools/setup_secrets.py --buffer                      # set the Buffer token; fills Buffer ids into config.json
    python tools/setup_secrets.py --ntfy                        # phone alerts on failures through ntfy.sh (optional)
    python tools/setup_secrets.py --check                       # run the 'check' workflow on GitHub and show its result

Keys go straight from Google or your keyboard into `gh secret set`. Nothing is printed or written to disk.
Needs the GitHub CLI, signed in (`gh auth login`) with access to this repository.
"""
import argparse
import base64
import getpass
import hashlib
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import publish as core  # noqa: E402

SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
PLACEHOLDER = re.compile(r"^(|PASTE.*|<.*>|.*_HERE)$", re.I)
OPTS = argparse.Namespace(no_browser=False, yes=False, repo=None)


def gh(*args, data=None, check=True):
    try:
        r = subprocess.run(["gh", *args], input=data, capture_output=True)
    except FileNotFoundError:
        sys.exit("error: the GitHub CLI (gh) is not installed: https://cli.github.com")
    out, err = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    if check and r.returncode:
        sys.exit(f"error: gh {' '.join(args[:3])}: {(err or out).strip()[-300:]}")
    return r.returncode, out


def repo():
    if not OPTS.repo:
        try:
            OPTS.repo = core.detect_repo(core.load_config())
        except core.ConfigError:
            OPTS.repo = gh("repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")[1].strip()
    return OPTS.repo


def set_secret(name, value):
    # bytes, not text: on Windows a text pipe would turn "\n" into "\r\n" and break multi-line keys
    gh("secret", "set", name, "-R", repo(), data=value.strip().encode("utf-8"))
    print(f"  saved {name} (encrypted, in {repo()})")


def existing_secrets():
    return {x["name"] for x in json.loads(gh("secret", "list", "-R", repo(), "--json", "name")[1] or "[]")}


def ask(prompt):
    try:
        return input(prompt)
    except EOFError:
        sys.exit("\nstopped (no input)")


def confirm(prompt):
    return OPTS.yes or ask(f"  {prompt} (y/n) ").strip().lower() in ("y", "yes")


# ------------------------------------------------------------------ YouTube
def read_client(path):
    try:
        c = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        sys.exit(f"error: cannot read the OAuth client file {path}: {e}")
    c = c.get("installed") or c.get("web") or {}
    if not c.get("client_id") or not c.get("client_secret"):
        sys.exit("error: that file is not an OAuth client JSON (Google Cloud > Credentials > OAuth client > Desktop app)")
    return c["client_id"], c["client_secret"]


def youtube(key, client_path):
    cfg = core.load_config()
    ch = cfg["channels"].get(key)
    if not ch:
        sys.exit(f"error: no channel {key!r} in config.json ({', '.join(cfg['channels'])})")
    print(f"\n[YouTube: channel {key!r}]")
    if not client_path:
        if not {"YT_CLIENT_ID", "YT_CLIENT_SECRET"} <= existing_secrets():
            sys.exit("  error: the first time, pass --client <the OAuth client JSON you downloaded from Google Cloud>")
        client_path = ask("  Path of the OAuth client JSON (needed to sign in; you can drag the file here): ").strip().strip('"')
    cid, csec = read_client(client_path)

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state, got = secrets.token_urlsafe(16), {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if q.get("state") == state:
                got.update(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<h2>Done. You can close this tab and go back to the terminal.</h2>")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{srv.server_address[1]}/"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPES, "access_type": "offline",
        "prompt": "consent select_account", "code_challenge": challenge, "code_challenge_method": "S256", "state": state})
    print(f"  Sign in with the Google account of the YouTube channel for {ch.get('name') or key!r}, pick that channel,")
    print("  and allow the permissions. 'Google hasn't verified this app' is expected for your own app:")
    print("  click Advanced, then 'Go to <your app> (unsafe)'.")
    if not OPTS.no_browser:
        webbrowser.open(url)
    print(f"  If no browser opened, open this link:\n  {url}\n  Waiting for Google ...")
    while "code" not in got and "error" not in got:
        srv.handle_request()
    if "error" in got:
        sys.exit(f"  error: Google answered {got['error']}")
    body = urllib.parse.urlencode({"code": got["code"], "client_id": cid, "client_secret": csec, "redirect_uri": redirect,
                                   "grant_type": "authorization_code", "code_verifier": verifier}).encode()
    try:
        tok = json.loads(urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", body), timeout=30).read())
    except urllib.error.HTTPError as e:
        sys.exit(f"  error: token exchange failed: {e.read()[:300]!r}")
    if not tok.get("refresh_token"):
        sys.exit("  error: Google returned no refresh token; run this again.")
    try:
        title = core.yt_channel_title(tok["access_token"])
    except RuntimeError as e:
        sys.exit(f"  error: {e}")
    print(f"  Signed in to the YouTube channel: {title}")
    if not confirm("Is this the right channel?"):
        sys.exit("  Stopped. Run again and pick the other channel (or brand account) in Google's list.")
    set_secret("YT_CLIENT_ID", cid)
    set_secret("YT_CLIENT_SECRET", csec)
    set_secret(core.yt_secret_name(key, ch), tok["refresh_token"])


# ------------------------------------------------------------------ Buffer
def buffer_setup():
    print("\n[Buffer]")
    print("  In Buffer: Settings > API, create a token and copy it. Typing is hidden.")
    token = getpass.getpass("  Buffer API token: ").strip()
    try:
        chans = core.buffer_channels(token)
    except Exception as e:
        sys.exit(f"  error: Buffer did not accept this token ({e}). Copy it again and re-run with --buffer.")
    print(f"\n  {'service':<10} {'name':<30} id")
    for c in chans:
        print(f"  {c['service']:<10} {c['name']:<30} {c['id']}")
    set_secret("BUFFER_TOKEN", token)
    fill_buffer_ids(chans)


def fill_buffer_ids(chans):
    """Write Buffer channel ids into config.json where it still has placeholders (or ids Buffer does not know)."""
    raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    known, changed = {c["id"] for c in chans}, False
    for key, ch in raw.get("channels", {}).items():
        for plat in ch.get("platforms", []):
            if plat not in core.BUFFER_PLATFORMS:
                continue
            cur = (ch.get("buffer") or {}).get(plat, "")
            if cur in known:
                continue
            options = [c for c in chans if c["service"] == plat]
            if not options:
                print(f"  ! {key}/{plat}: no {plat} channel is connected in this Buffer account (connect it in Buffer first)")
                continue
            pick = options[0]
            if len(options) > 1:
                for i, c in enumerate(options, 1):
                    print(f"    {i}. {c['name']}")
                n = ask(f"  Which {plat} account is channel {key!r}? number: ").strip()
                if not n.isdigit() or not 1 <= int(n) <= len(options):
                    print("  skipped")
                    continue
                pick = options[int(n) - 1]
            if PLACEHOLDER.match(str(cur)) or confirm(f"{key}/{plat} is {cur!r}, which Buffer does not know. Use {pick['name']}?"):
                ch.setdefault("buffer", {})[plat] = pick["id"]
                changed = True
                print(f"  {key}/{plat} -> {pick['name']} ({pick['id']})")
    if changed:
        (ROOT / "config.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print("\n  config.json updated. Commit and push it:  git commit -am \"Buffer channel ids\" && git push")


# ------------------------------------------------------------------ alerts and check
def ntfy_setup():
    print("\n[ntfy alerts]")
    topic = ask("  ntfy topic (Enter = make a random one; or a full URL for your own ntfy server): ").strip()
    topic = topic or "shorts-autopost-" + secrets.token_hex(8)
    set_secret("NTFY_TOPIC", topic)
    url = topic if topic.startswith("http") else f"https://ntfy.sh/{topic}"
    try:
        urllib.request.urlopen(urllib.request.Request(url, b"Test alert from shorts-autopost", {"Title": "shorts-autopost"}), timeout=20)
        print("  sent a test alert")
    except Exception as e:
        print(f"  test alert failed: {e}")
    print(f"  Install the ntfy app on your phone and subscribe to: {topic}")
    print("  Anyone who knows the topic can read the alerts, so keep it to yourself.")


def run_check():
    print("\n[check] running the 'check' workflow on GitHub (posts nothing) ...")
    gh("workflow", "run", "check.yml", "-R", repo())
    time.sleep(6)
    rid = None
    for _ in range(10):
        runs = json.loads(gh("run", "list", "-R", repo(), "--workflow", "check.yml", "-L", "1", "--json", "databaseId,status")[1] or "[]")
        if runs:
            rid = runs[0]["databaseId"]
            break
        time.sleep(3)
    if not rid:
        sys.exit("  could not find the run; open the Actions tab on GitHub")
    gh("run", "watch", str(rid), "-R", repo(), "--exit-status", check=False)
    log = gh("run", "view", str(rid), "-R", repo(), "--log", check=False)[1]
    lines = [ln.split("\t")[-1] for ln in log.splitlines()]
    keep = [ln for ln in lines if re.search(r"^\S*\s*(OK|FAIL|skip)\s|queue:|failed |checks", ln)]
    print("\n".join(keep[-40:]) or log[-2500:])


def main():
    ap = argparse.ArgumentParser(description="Set the publisher's GitHub secrets.")
    ap.add_argument("--client", help="OAuth client JSON (Desktop app) downloaded from Google Cloud")
    ap.add_argument("--youtube", metavar="CHANNEL", help="only (re)connect this channel's YouTube account")
    ap.add_argument("--buffer", action="store_true", help="only set the Buffer token (and fill the ids into config.json)")
    ap.add_argument("--ntfy", action="store_true", help="only set up phone alerts")
    ap.add_argument("--check", action="store_true", help="only run the check workflow")
    ap.add_argument("--no-check", action="store_true", help="do not run the check at the end")
    ap.add_argument("--no-browser", action="store_true", help="print the Google link instead of opening a browser")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmations")
    ap.add_argument("--repo", help="owner/name (default: this clone's GitHub remote)")
    a = ap.parse_args()
    OPTS.no_browser, OPTS.yes, OPTS.repo = a.no_browser, a.yes, a.repo
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    print(f"Repository: {repo()}")
    try:
        if a.check:
            return run_check()
        if a.youtube:
            youtube(a.youtube, a.client)
        elif a.buffer:
            buffer_setup()
        elif a.ntfy:
            ntfy_setup()
        else:
            cfg = core.load_config()
            client = a.client
            for key, ch in cfg["channels"].items():
                if "youtube" in ch["platforms"]:
                    youtube(key, client)
            if any(p in core.BUFFER_PLATFORMS for ch in cfg["channels"].values() for p in ch["platforms"]):
                buffer_setup()
        if not a.no_check and not a.ntfy:
            print("\nIf config.json changed, push it before the check reads it.")
            if confirm("Run the check on GitHub now?"):
                run_check()
    except core.ConfigError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()

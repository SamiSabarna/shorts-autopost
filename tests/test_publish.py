"""Tests for the parts of publish.py and tools/manage.py that decide what gets posted, when and how.

Run: python -m unittest discover -s tests -v   (standard library only; no network, no secrets)
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import publish as core  # noqa: E402
import manage  # noqa: E402

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


def config(**over):
    cfg = {**core.DEFAULTS, "channels": {
        "main": {"platforms": ["youtube", "instagram", "facebook", "tiktok"], "slots": ["09:00", "18:00"], "cover_ms": 900,
                 "youtube": {"language": "en", "category_id": "27"},
                 "buffer": {"instagram": "ig1", "facebook": "fb1", "tiktok": "tt1"}},
        "second": {"platforms": ["instagram"], "slots": ["10:00"], "buffer": {"instagram": "ig2"}}}}
    cfg.update(over)
    return cfg


def row(vid, at, status="pending", channel="main", **extra):
    return {"id": vid, "channel": channel, "publish_at_utc": at, "status": status, "meta": {}, **extra}


class DueRows(unittest.TestCase):
    def test_only_pending_rows_whose_time_has_come_oldest_first(self):
        q = [row("later", "2026-12-06T12:01"), row("b", "2026-12-06T11:00"), row("a", "2026-12-06T10:00"),
             row("done", "2026-12-06T09:00", "posted"), row("bad", "2026-12-06T09:00", "failed")]
        self.assertEqual([r["id"] for r in core.due_rows(config(), q, NOW)], ["a", "b"])

    def test_at_most_max_posts_per_run(self):
        q = [row(f"v{i}", f"2026-12-06T0{i}:00") for i in range(5)]
        self.assertEqual(len(core.due_rows(config(max_posts_per_run=2), q, NOW)), 2)

    def test_ids_filter_and_finished_rows(self):
        q = [row("a", "2026-12-06T10:00"), row("b", "2026-12-06T10:30"),
             row("c", "2026-12-06T10:00", channel="second", instagram_id="buffer:x")]
        self.assertEqual([r["id"] for r in core.due_rows(config(), q, NOW, {"b"})], ["b"])
        self.assertEqual(core.due_rows(config(), q, NOW, set()), [])
        self.assertNotIn("c", [r["id"] for r in core.due_rows(config(), q, NOW)])  # nothing left to post

    def test_missing_respects_row_platforms(self):
        r = row("a", "2026-12-06T10:00", platforms=["youtube", "tiktok"], youtube_id="yt")
        self.assertEqual(core.missing(config(), r), ["tiktok"])

    def test_unknown_channel_is_a_config_error(self):
        with self.assertRaises(core.ConfigError):
            core.missing(config(), row("a", "2026-12-06T10:00", channel="nope"))

    def test_parse_ids(self):
        self.assertIsNone(core.parse_ids(None))
        self.assertEqual(core.parse_ids(""), set())
        self.assertEqual(core.parse_ids(" a, b ,,"), {"a", "b"})


class Payloads(unittest.TestCase):
    def setUp(self):
        self.cfg = config()
        self.r = row("clip", "2026-12-06T10:00", meta={
            "caption": "General caption", "captions": {"tiktok": "TikTok caption"},
            "youtube": {"title": "A <great> title " + "x" * 120, "description": "Desc <b>", "tags": ["a"]}})

    def test_instagram_is_a_reel_shared_to_feed_with_cover(self):
        inp = core.buffer_input(self.cfg, self.r, "instagram", "https://x/v/clip.mp4")
        self.assertEqual(inp["channelId"], "ig1")
        self.assertEqual(inp["mode"], "shareNow")
        self.assertEqual(inp["text"], "General caption")
        self.assertEqual(inp["metadata"], {"instagram": {"type": "reel", "shouldShareToFeed": True}})
        self.assertEqual(inp["assets"][0]["video"], {"url": "https://x/v/clip.mp4", "metadata": {"thumbnailOffset": 900}})

    def test_facebook_reel_and_tiktok_caption_override(self):
        fb = core.buffer_input(self.cfg, self.r, "facebook", "u")
        self.assertEqual(fb["metadata"], {"facebook": {"type": "reel"}})
        self.assertNotIn("metadata", fb["assets"][0]["video"])
        self.assertEqual(core.buffer_input(self.cfg, self.r, "tiktok", "u")["text"], "TikTok caption")

    def test_row_cover_ms_beats_channel_default(self):
        self.r["cover_ms"] = 2500
        self.assertEqual(core.buffer_input(self.cfg, self.r, "tiktok", "u")["assets"][0]["video"]["metadata"]["thumbnailOffset"], 2500)

    def test_youtube_body(self):
        body = core.youtube_body(self.cfg, self.r)
        s = body["snippet"]
        self.assertLessEqual(len(s["title"]), 100)
        self.assertNotIn("<", s["title"] + s["description"])
        self.assertEqual(s["categoryId"], "27")
        self.assertEqual(s["defaultLanguage"], "en")
        self.assertEqual(body["status"], {"privacyStatus": "public", "selfDeclaredMadeForKids": False})

    def test_youtube_title_falls_back_to_caption_then_id(self):
        self.assertEqual(core.youtube_body(self.cfg, row("x", "t", meta={"caption": "Cap"}))["snippet"]["title"], "Cap")
        self.assertEqual(core.youtube_body(self.cfg, row("only-id", "t"))["snippet"]["title"], "only-id")


class ConfigAndEnvironment(unittest.TestCase):
    def test_valid_config(self):
        self.assertEqual(core.validate_config(config()), [])

    def test_config_errors(self):
        cfg = config(timezone="Mars/Olympus", max_attempts=0)
        cfg["channels"]["main"]["platforms"].append("myspace")
        cfg["channels"]["second"]["buffer"] = {}
        cfg["channels"]["second"]["slots"] = ["25:00"]
        problems = "\n".join(core.validate_config(cfg))
        for needle in ("myspace", "second: instagram needs", "25:00", "max_attempts", "Mars/Olympus"):
            self.assertIn(needle, problems)

    def test_release_must_outlive_staging(self):
        self.assertTrue(core.validate_config(config(keep_staged_hours=48, delete_release_after_days=2)))

    def test_pages_base(self):
        self.assertEqual(core.pages_base({}, "Alice/shorts"), "https://alice.github.io/shorts")
        self.assertEqual(core.pages_base({}, "Alice/alice.github.io"), "https://alice.github.io")
        self.assertEqual(core.pages_base({"pages_base": "https://cdn.example.com/"}, "a/b"), "https://cdn.example.com")

    def test_secret_from_env_or_secrets_json(self):
        env = {"SECRETS_JSON": json.dumps({"BUFFER_TOKEN": "tok\r\n"}), "YT_CLIENT_ID": "id"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("BUFFER_TOKEN", None)
            self.assertEqual(core.secret("BUFFER_TOKEN"), "tok")
            self.assertEqual(core.secret("YT_CLIENT_ID"), "id")
            self.assertIsNone(core.secret("NOPE"))

    def test_youtube_secret_name(self):
        self.assertEqual(core.yt_secret_name("my-channel", {}), "YT_REFRESH_TOKEN_MY_CHANNEL")
        self.assertEqual(core.yt_secret_name("x", {"youtube": {"token_secret": "CUSTOM"}}), "CUSTOM")

    def test_time_zones(self):
        self.assertEqual(core.parse_tz("UTC"), timezone.utc)
        self.assertEqual(core.parse_tz("+03:00").utcoffset(None), timedelta(hours=3))
        self.assertEqual(core.parse_tz("-0530").utcoffset(None), -timedelta(hours=5, minutes=30))
        self.assertEqual(core.to_local("2026-12-06T10:00", core.parse_tz("+03:00")), "2026-12-06 13:00")

    def test_detect_repo_from_ssh_and_https_remotes(self):
        for url in ("git@github.com:Alice/shorts.git", "https://github.com/Alice/shorts", "https://github.com/Alice/shorts.git/"):
            with mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch.object(core, "run", return_value=mock.Mock(stdout=url + "\n")):
                os.environ.pop("GITHUB_REPOSITORY", None)
                self.assertEqual(core.detect_repo({}), "Alice/shorts")


class QueueFiles(unittest.TestCase):
    def test_merge_puts_this_runs_rows_on_top(self):
        remote = [row("a", "1"), row("b", "2"), row("new-from-laptop", "3")]
        mine = {"b": row("b", "2", "posted"), "c": row("c", "4")}
        merged = core.merge_rows(remote, mine)
        self.assertEqual([r["id"] for r in merged], ["a", "b", "new-from-laptop", "c"])
        self.assertEqual(merged[1]["status"], "posted")

    def test_save_sorts_and_keeps_unicode(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "queue.json"
            q = [row("b", "2026-12-07T10:00", meta={"caption": "مرحبا ✨"}), row("a", "2026-12-06T10:00")]
            core.save_queue(q, p)
            self.assertEqual([r["id"] for r in core.load_queue(p)], ["a", "b"])
            self.assertIn("مرحبا ✨", p.read_text(encoding="utf-8"))

    def test_shipped_config_and_queue_are_valid(self):
        cfg = core.load_config(ROOT / "config.json")
        self.assertIsInstance(core.load_queue(ROOT / "queue.json"), list)
        self.assertIn("channels", cfg)


class Slots(unittest.TestCase):
    def test_next_free_slots_skip_past_and_taken_and_convert_to_utc(self):
        cfg = config(timezone="+03:00")  # slots 09:00 and 18:00 local = 06:00 and 15:00 UTC
        now = datetime(2026, 12, 6, 7, 0, tzinfo=timezone.utc)  # 10:00 local: today's 09:00 has passed
        taken = {"2026-12-06T15:00"}
        gen = manage.next_slots(cfg, "main", taken, now=now)
        self.assertEqual([next(gen), next(gen)], ["2026-12-07T06:00", "2026-12-07T15:00"])

    def test_start_date(self):
        gen = manage.next_slots(config(), "second", set(), start=date(2027, 1, 1), now=NOW)
        self.assertEqual(next(gen), "2027-01-01T10:00")

    def test_parse_at_uses_the_configured_zone(self):
        self.assertEqual(manage.parse_at("2026-12-24 18:30", core.parse_tz("+02:00")), "2026-12-24T16:30")
        self.assertEqual(manage.parse_at("2026-12-24T18:30", timezone.utc), "2026-12-24T18:30")

    def test_reslot_moves_only_overdue_rows_into_free_slots(self):
        q = [row("old1", "2026-12-01T09:00"), row("old2", "2026-12-02T09:00"),
             row("booked", "2026-12-06T18:00"), row("later", "2027-01-01T09:00"), row("gone", "2026-12-01T09:00", "posted")]
        args = mock.Mock(channel="main", start=None, all=False)
        with mock.patch.object(manage, "pull"), mock.patch.object(manage, "commit_and_push") as push,              mock.patch.object(core, "load_queue", return_value=q), mock.patch.object(core, "now_utc", return_value=NOW),              contextlib.redirect_stdout(io.StringIO()):
            manage.cmd_reslot(config(), args)
        times = {r["id"]: r["publish_at_utc"] for r in q}
        # 12:00 UTC now: today's 18:00 is booked, so the overdue rows take tomorrow 09:00 and 18:00
        self.assertEqual((times["old1"], times["old2"]), ("2026-12-07T09:00", "2026-12-07T18:00"))
        self.assertEqual((times["booked"], times["later"], times["gone"]), ("2026-12-06T18:00", "2027-01-01T09:00", "2026-12-01T09:00"))
        self.assertEqual(push.call_args[0][1], {"old1", "old2"})

    def test_slug_and_ids(self):
        self.assertEqual(manage.slug("My clip (final) v2"), "My-clip-final-v2")
        self.assertTrue(core.ID_RE.fullmatch(manage.slug("Ünïcode name!")))


if __name__ == "__main__":
    unittest.main()

"""Four repairs of 2026-12-26: followed topics, word about a finished task, the user's own YouTube channels, QR codes.
No internet, no AI model and no real notification: everything is made up and written to a temporary folder."""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import zlib
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock
from pathlib import Path
from unittest import mock

from tests._kit import ready

ready()
from openjarvis.core.types import ToolResult  # noqa: E402
from openjarvis.scheduler import SchedulerStore, TaskScheduler  # noqa: E402
from openjarvis.scheduler import scheduler as sched  # noqa: E402
from openjarvis.server import memory_map, self_care  # noqa: E402
from openjarvis.tools import jarvis_more  # noqa: E402
from openjarvis.tools import jarvis_self_follow_topic as topics  # noqa: E402
from openjarvis.tools import jarvis_self_qr as qr  # noqa: E402
from openjarvis.tools.web_search import WebSearchTool  # noqa: E402

ROOT = Path(topics.__file__).resolve().parents[4]
_spec = importlib.util.spec_from_file_location("image_tools_server", ROOT / "image-tools" / "image_tools_server.py")
tube = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tube)
HELPER = ROOT / "image-tools" / ".venv" / "Scripts" / "python.exe"      # on an installed Jarvis: has a QR reader (cv2)
STARS, ROBOTS = "UCab1_-cD2ab1_-cD2Ef3gH4", "UCzy9_-xW8zy9_-xW8Vu7tS6"  # made-up channels


class Folder(unittest.TestCase):
    """A temporary folder, and changes to a module that are undone after the test."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def swap(self, where, **new):
        for name, value in new.items():
            p = mock.patch.object(where, name, value)
            p.start()
            self.addCleanup(p.stop)


class FollowTopic(Folder):
    def setUp(self):
        super().setUp()
        self.web, self.asked = [], []
        self.swap(topics, TOPICS_DIR=self.dir / "topics")
        self.swap(WebSearchTool, execute=lambda tool, **p: self.search(p["query"]))

    def search(self, query):
        """Answers in the web search's own format. self.web: [(title, text)], or the reason why nothing is found."""
        self.asked.append(query)
        if isinstance(self.web, str):
            return ToolResult(tool_name="web_search", content="No results found.", success=True, metadata={"fallback_reason": self.web})
        return ToolResult(tool_name="web_search", success=True, content="\n\n---\n\n".join(
            f"### {title}\nSource: https://example.com/{title.split()[0].lower()}\nSummary: {text}" for title, text in self.web))

    def do(self, action, topic="Star Lab", **more):
        r = topics.FollowTopicTool().execute(action=action, topic=topic, **more)
        return r.success, r.content

    def test_all_five_actions(self):
        self.web = [("Rocket sales", "Dec 2, 2026 · Star Lab earned $12.3 billion."), ("Telescope", "It sees very old stars.")]
        ok, said = self.do("follow")
        self.assertTrue(ok, said)
        self.assertIn("Saved 2 new findings and 2 new source links", said)
        self.assertEqual((len(self.asked), all("Star Lab" in q for q in self.asked)), (5, True))
        book = (self.dir / "topics" / "star_lab.md").read_text(encoding="utf-8")
        for part in ("2026-12-02", "| $12.3 billion |", "https://example.com/rocket", "https://example.com/telescope"):
            self.assertIn(part, book)
        self.assertIn("nothing was added", self.do("update")[1])
        self.web.append(("Moon base", "3 hours ago · The first house stands."))
        self.assertIn("Saved 1 new finding and 1 new source link", self.do("update", background=False)[1])
        ok, said = self.do("ask", "how is Star Lab doing", question="How much did they earn?")
        self.assertTrue(ok, said)
        for part in ("How much did they earn?", "earned $12.3 billion", "https://example.com/rocket", "The first house stands"):
            self.assertIn(part, said)
        self.assertIn("Following 1 topic:\n- Star Lab: 3 findings saved", self.do("list", "")[1])
        self.assertFalse(self.do("unfollow", "Star")[0])                 # deleting needs the exact name
        self.assertTrue(self.do("unfollow", "star lab")[0])
        self.assertEqual(self.do("list", "")[1], "No topic is followed yet.")

    def test_never_says_saved_when_nothing_was(self):
        self.web = "the search site blocked us"
        ok, said = self.do("follow")
        self.assertFalse(ok)
        self.assertIn("nothing was saved", said)
        self.assertIn("the search site blocked us", said)
        self.assertIn("still empty", self.do("ask", question="Any news?")[1])
        self.assertIn("last problem", self.do("list")[1])
        self.web = [("Rocket sales", "It works again.")]
        self.assertTrue(self.do("update")[0])
        self.swap(WebSearchTool, execute=mock.Mock(side_effect=OSError("no internet")))
        ok, said = self.do("update")
        self.assertEqual((ok, "nothing was saved" in said, "no internet" in said), (False, True, True), said)
        self.assertIn("It works again", self.do("ask")[1])               # what was there is still there
        self.assertFalse(self.do("ask", "Moon")[0])
        self.assertFalse(self.do("dance")[0])

    def test_the_same_page_is_not_new_every_day(self):
        self.web = [("Rocket sales", "3 days ago · Words about rockets.")]
        self.do("follow")
        self.web = [("Rocket sales", "4 days ago · Another piece of the same old page.")]
        self.assertIn("nothing was added", self.do("update")[1])
        self.web = [("Rocket sales", "1 day ago · The page has news now.")]
        self.assertIn("Saved 1 new finding and 0 new source links", self.do("update")[1])


class Assistant:
    """Stands in for the running Jarvis: gives the answer it was made with."""

    def __init__(self, answer):
        self.answer = answer

    def ask(self, prompt, **k):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class JarvisSystem(Assistant):
    """Has the name of the real one."""


class TaskDone(Folder):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"OPENJARVIS_TASK_RESULTS_DIR": str(self.dir / "results")})
        p.start()
        self.addCleanup(p.stop)
        self.sent = []

    def note(self, *message):
        self.sent.append(message)

    def finish(self):
        for t in threading.enumerate():
            if t.name == "jarvis-task-notice":
                t.join(10)

    def run_task(self, answer, notify, system=Assistant):
        store = SchedulerStore(self.dir / f"{time.monotonic_ns()}.db")
        self.addCleanup(store.close)
        s = TaskScheduler(store, system(answer), notify=notify)
        task = s.create_task("Write the **morning** report", "once", "2026-01-01T00:00:00+00:00")
        s._execute_task(task)
        return store.get_task(task.id)["status"], store.get_run_logs(task.id)

    def told(self, answer, notify="collect", system=Assistant):
        self.sent.clear()
        self.run_task(answer, self.note if notify == "collect" else notify, system)
        self.finish()
        return list(self.sent)

    def test_one_message_in_plain_words(self):
        said = self.told({"content": "<think>hm</think>## Gold\n\n**71,000** rupees, see [the list](https://example.com/x).\n- up *2 %*"})
        self.assertEqual(said, [("Done: Write the morning report", "Gold. 71,000 rupees, see the list. up 2 %")])
        said = self.told({"content": "word " * 500})
        self.assertEqual((len(said), len(said[0][1]) <= 180, said[0][1].endswith("word...")), (1, True, True))
        start = time.monotonic()
        self.told({"content": "<think>" * 50_000})                         # took minutes and held up all of Jarvis
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(self.told({"content": ""})[0][1], "It is finished, but there was no answer to show.")

    def test_says_when_it_did_not_work(self):
        for answer, words in ((OSError("no internet"), "It stopped with an error: no internet"),
                              ({"content": "The key is wrong.", "error": True}, "The key is wrong."),
                              ({"content": "Half a list", "metadata": {"max_turns_exceeded": True}},
                               "Not finished, it took too many steps. Half a list")):
            with self.subTest(words), self.assertLogs() if isinstance(answer, Exception) else nullcontext():
                self.assertEqual(self.told(answer), [("Didn't work: Write the morning report", words)])

    def test_not_a_second_time_when_the_task_rang_the_phone(self):
        def used(tool, **args):
            return {"content": "Told you.", "tool_results": [{"tool_name": tool, "success": True, "arguments": args}]}
        self.assertEqual(self.told(used("call_me", message="Wake up")), [])
        self.assertEqual(len(self.told(used("call_me", message="Wake up", in_minutes=30))), 1)       # will ring later: not told yet
        self.assertEqual(len(self.told(used("set_reminder", text="Wake up"))), 1)

    def test_a_slow_or_broken_notification_does_not_matter(self):
        hold = threading.Event()

        def send(*message):
            hold.wait(20)
            raise OSError("no phone")
        with self.assertLogs(sched.logger, "ERROR"):
            start = time.monotonic()
            status, runs = self.run_task({"content": "ok"}, send)
            self.assertLess(time.monotonic() - start, 5)
            hold.set()
            self.finish()
        self.assertEqual((status, bool(runs[0]["success"])), ("completed", True))

    def test_only_the_running_jarvis_sends_real_ones(self):
        self.swap(sched, _tell=self.note)
        self.assertEqual(self.told({"content": "ok"}, None), [])
        with mock.patch.dict(os.environ):
            del os.environ["OPENJARVIS_TASK_RESULTS_DIR"]
            self.assertEqual(self.told({"content": "ok"}, None, JarvisSystem), [])
        self.assertEqual(self.told({"content": "ok"}, None, JarvisSystem), [("Done: Write the morning report", "ok")])

    def test_words_from_a_web_page_cannot_run_as_a_command(self):
        self.swap(self_care, tell=self.note)
        sched._tell("It\u2019s done", "\u2018a\u2019; b \u201ac\u201b")      # PowerShell ends a text at each of these quotes
        self.assertEqual(self.sent, [("It's done", "'a'; b 'c'")])


def at(days_ago, hour, minute=0):
    """That time on this PC's clock, written the way YouTube's feed does (UTC)."""
    day = datetime.combine(date.today() - timedelta(days=days_ago), clock(hour, minute))
    return day.astimezone(timezone.utc).isoformat()


def feed(name, *videos):
    """A channel's public feed: videos are (id, title, published, views, is a Short)."""
    return ('<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/" '
            f'xmlns="http://www.w3.org/2005/Atom"><title>{name}</title>' + "".join(
                f'<entry><yt:videoId>{i}</yt:videoId><title>{title}</title><published>{when}</published>'
                f'<link rel="alternate" href="https://www.youtube.com/{"shorts/" if short else "watch?v="}{i}"/>'
                f'<media:group><media:community><media:starRating count="3"/><media:statistics views="{views}"/>'
                "</media:community></media:group></entry>" for i, title, when, views, short in videos) + "</feed>")


class OwnChannels(Folder):
    def ask(self, *_):                    # the spare is silent here: these tests are about the feed
        raise OSError("no internet in tests")

    def setUp(self):
        super().setUp()
        self.feeds = {STARS: feed("Star Gazing", ("a1", "Black holes", at(0, 0), 1200, True), ("a2", "Mars", at(1, 16, 5), 300, False),
                                  ("a3", "Moon", at(5, 9), 9000, False)),
                      ROBOTS: feed("Robot Lab", ("b1", "Arms", at(9, 9), 50, False))}
        self.settings = self.dir / "JARVIS-SETTINGS.txt"
        self.settings.write_text("VOICE_WORDS=hello\n", encoding="utf-8")
        self.swap(tube, ROOT=self.dir, YT_STATS=self.dir / "data" / "youtube-stats.json", _yt_get=self.get, _yt_ask=self.ask)
        self.swap(tube.time, sleep=lambda s: None)

    def get(self, url):
        for cid, handle in ((STARS, "@stars"), (ROBOTS, "@robots")):
            if handle in url:
                return f'{{"externalId":"{cid}"}}'
            if cid in url and cid in self.feeds:
                return self.feeds[cid]
        raise OSError("not there")

    def do(self, action, channel=""):
        return tube.tool_youtube_studio(action=action, channel=channel)

    def both(self):
        self.settings.write_text(f"VOICE_WORDS=hello\nYOUTUBE_CHANNEL={STARS}, {ROBOTS}\n", encoding="utf-8")

    def saved(self):
        return re.findall(r"(?m)^YOUTUBE_CHANNEL=(.*)$", self.settings.read_text(encoding="utf-8"))

    def test_remembers_several_channels(self):
        self.assertIn("add_channel", self.do("today"))                     # none known yet: says how to add them
        self.assertIn("only channel", self.do("add_channel", "@stars"))
        for _ in range(2):                                                 # twice the same is still one
            self.assertIn("one of the user's 2 channels", self.do("add_channel", "https://www.youtube.com/@robots"))
        self.assertEqual(self.saved(), [f"{STARS},{ROBOTS}"])
        self.assertIn("It replaced 1", self.do("set_channel", "@robots"))
        self.assertEqual(self.saved(), [ROBOTS])
        self.assertIn("VOICE_WORDS=hello", self.settings.read_text(encoding="utf-8"))
        self.feeds.clear()
        self.assertIn("nothing is saved", self.do("add_channel", "@stars"))
        self.assertEqual(self.saved(), [ROBOTS])

    def test_what_went_public_today(self):
        self.both()
        said = self.do("today")
        for part in ("Channel Star Gazing: 1 went public today:\n- 00:00: Black holes (Short, 1,200 views)\n"
                     "Yesterday:\n- 16:05: Mars (video, 300 views)\nThe newest before that: Moon (video)",
                     "Channel Robot Lab: nothing went public today.\nYesterday: nothing.\nThe newest before that: Arms (video)",
                     "Only public videos can be seen this way", "private or scheduled"):
            self.assertIn(part, said)
        self.assertNotIn("Robot Lab", self.do("today", "star gazing"))
        self.feeds[ROBOTS] = feed("Robot Lab", *((f"c{n}", f"Part {n}", at(0, 0), n, True) for n in range(15)))
        self.assertIn("only the latest 15", self.do("today", "Robot Lab"))  # YouTube's list is full: there may be more
        del self.feeds[ROBOTS]
        said = self.do("today", "Robot Lab")                               # its name is not known now: says why
        self.assertIn(f"Couldn't read the channel {ROBOTS}", said)
        said = self.do(" Today ")                                          # one that can't be read doesn't hide the other
        self.assertIn("Black holes", said)
        self.assertIn(f"Couldn't read the channel {ROBOTS}", said)

    def test_growth_and_ideas_cover_all_channels(self):
        self.both()
        said = self.do("stats")
        for part in ("Channel Star Gazing - latest 3 uploads have 10,500 views", "Channel Robot Lab - latest 1 uploads have 50 views",
                     "First check saved"):
            self.assertIn(part, said)
        f = self.dir / "data" / "youtube-stats.json"
        old = json.loads(f.read_text(encoding="utf-8"))
        old[0]["at"] -= 86400
        old[0]["views"].update(a1=1000, a2=305, b1=20)
        f.write_text(json.dumps(old), encoding="utf-8")
        said = self.do("stats")
        for part in ("+200 since", "-5 since", "+30 since"):               # YouTube takes some views back now and then
            self.assertIn(part, said)
        said = self.do("ideas")
        self.assertLess(said.index("Moon"), said.index("Black holes"))     # best first
        self.assertIn("Arms", said)

    def test_the_time_is_shown_while_it_matters(self):
        said = tube.tool_youtube_latest("@stars", 3)
        self.assertRegex(said, r"Black holes - Short, published \d\d \w+ \d{4}, 00:00 \(")
        self.assertRegex(said, r"Moon - video, published \d\d \w+ \d{4} \(")

    def test_the_chat_model_is_told(self):
        _, text, properties, _ = tube.TOOLS["youtube_studio"]
        for words in ("did today's videos go public", "are my videos up"):
            self.assertIn(words, text[:500])                               # it sees the first 500 letters
        self.assertLessEqual({"today", "add_channel", "set_channel"}, set(properties["action"]["enum"]))

    def test_the_memory_map_knows_them_all(self):
        real = memory_map._con

        def con():
            c = real()
            self.addCleanup(c.close)                                       # an open file could not be deleted afterwards
            return c
        self.swap(memory_map, _con=con, ROOT=self.dir, DATA=self.dir, DB=self.dir / "map.db", MEMORY_MD=self.dir / "MEMORY.md")
        self.swap(jarvis_more, upcoming=lambda days: [])
        self.settings.write_text(f"YOUTUBE_CHANNEL={STARS}\n", encoding="utf-8")
        memory_map.seed()
        memory_map.upsert("project", "YouTube channel", "Started in 2025")  # told by the user: stays
        self.both()
        memory_map.seed()
        node = next(n for n in memory_map.graph()["nodes"] if n["title"] == "YouTube channel")
        self.assertIn(f"Their 2 channels (ids {STARS}, {ROBOTS})", node["details"])
        self.assertIn("Started in 2025", node["details"])
        self.assertNotIn("Their channel", node["details"])


class YouTubeSpare(OwnChannels):
    """The feed was down for a whole morning: YouTube's own list of uploads is read instead."""

    def ask(self, path, body, only):
        if path == "browse":
            return {"contents": [{"lockupViewModel": {"contentId": f"v{n}", "metadata": {"title": {"content": f"Video {n}"}}}} for n in (1, 2)]}
        return {"microformat": {"publishDate": self.when, "ownerChannelName": "My channel"}, "videoDetails": {"viewCount": "12", "lengthSeconds": "40"}}

    def test_the_list_is_read_when_the_feed_is_down(self):
        self.when = "2026-12-26T22:30:00-08:00"
        with mock.patch.object(tube, "_yt_feed", side_effect=OSError), mock.patch.object(tube.time, "sleep"):
            name, videos, wrong = tube._yt_read("UC" + "a" * 22)
        self.assertEqual((name, wrong, len(videos)), ("My channel", "", 2))
        self.assertEqual((videos[0]["title"], videos[0]["views"], videos[0]["short"]), ("Video 1", 12, True))
        self.assertEqual(videos[0]["published"], "2026-12-27T06:30:00+00:00")

    def test_a_day_is_never_guessed(self):
        self.when = ""
        with mock.patch.object(tube, "_yt_feed", side_effect=OSError), mock.patch.object(tube.time, "sleep"):
            _, videos, wrong = tube._yt_read("UC" + "a" * 22)
        self.assertEqual(videos, [])
        self.assertIn("Couldn't read", wrong)


class QrCode(Folder):
    CARD = "BEGIN:VCARD\nVERSION:3.0\nN:Rao;Asha\nFN:Asha Rao\nTEL:+910000000000\nEMAIL:asha@example.com\nEND:VCARD"
    TEXTS = ("https://example.com/watch?v=abc&t=42", r"WIFI:T:WPA;S:Home Net;P:ab;cd\\;;", CARD,
             ("The quick brown fox, 1234567890. " * 10)[:300])

    def setUp(self):
        super().setUp()
        self.swap(qr, _folder=lambda: self.dir / "Images")

    def make(self, data, filename="qr_code.png"):
        r = qr.JarvisSelfQrTool().execute(data=data, filename=filename)
        self.assertTrue(r.success, r.content)
        return Path(re.search(r"saved: (.+\.png) \(\d+ x \d+ pixels\)", r.content)[1])     # the answer names the full path

    def test_draws_what_another_maker_draws(self):
        # OpenCV's own QR maker gives exactly these drawings (compared on 2026-12-26): one block, several blocks, many
        for text, known in (("Hello, world!", "60e12c4292e42968"), ("Hello, world! " * 14, "5496285a5290434e"),
                            ("Hello, world! " * 40, "3f088ecaba814f38")):
            rows = qr._qr(text.encode())
            self.assertEqual(hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16], known, len(rows))

    def test_every_size_holds_what_the_standard_says(self):
        for version, most in ((1, 14), (2, 26), (6, 106), (7, 122), (9, 180), (10, 213), (21, 711), (40, 2331)):
            self.assertEqual(qr._codewords(b"x" * most)[0], version)
            if version < 40:
                self.assertEqual(qr._codewords(b"x" * (most + 1))[0], version + 1)
        r = qr.JarvisSelfQrTool().execute(data="x" * 2332)
        self.assertEqual((r.success, "too long" in r.content, (self.dir / "Images").exists()), (False, True, False))
        self.assertFalse(qr.JarvisSelfQrTool().execute(data=" ").success)

    def test_the_picture(self):
        png = self.make("Hello, world!").read_bytes()
        wide, high, bits, colour = struct.unpack(">IIBB", png[16:26])
        self.assertEqual((wide, bits, colour), (high, 8, 0))
        self.assertGreaterEqual(wide, 600)
        n = png.index(b"IDAT")
        raw = zlib.decompress(png[n + 4:n + 4 + int.from_bytes(png[n - 4:n], "big")])
        rows, step = [raw[y * (wide + 1) + 1:(y + 1) * (wide + 1)] for y in range(high)], wide // (21 + 8)
        self.assertEqual(set(raw), {0, 255})
        small = ["".join("01"[p == 0] for p in rows[y][step // 2::step]) for y in range(step // 2, high, step)]
        blank = ["0" * 29] * 4                                             # the quiet border: 4 white squares on every side
        self.assertEqual(small, blank + [f"0000{r}0000" for r in qr._qr(b"Hello, world!")] + blank)

    def test_the_file_name_is_safe_and_nothing_is_overwritten(self):
        first = self.make("one", "Home.png")
        before = first.read_bytes()
        self.assertEqual([self.make("two", "Home").name, self.make("three", "home.PNG").name], ["Home (2).png", "home (3).png"])
        self.assertEqual(first.read_bytes(), before)
        for asked, name in (("..\\..\\Win: \"dows\"?.png", "Win dows.png"), ("C:/x/y.png", "y.png"), ("", "qr_code.png"),
                            ("con", "qr_code con.png"), (" . ", "qr_code (2).png")):
            self.assertEqual(self.make("x", asked), self.dir / "Images" / name)

    @unittest.skipUnless(HELPER.exists(), "needs the picture helper of an installed Jarvis")
    def test_a_reader_reads_it_back(self):
        made = [str(self.make(t)) for t in self.TEXTS]
        code = ("import cv2, json, sys; import numpy as np; print(json.dumps([cv2.QRCodeDetector().detectAndDecode("
                "cv2.imdecode(np.fromfile(p, np.uint8), 0))[0] for p in sys.argv[1:]]))")
        r = subprocess.run([str(HELPER), "-I", "-X", "utf8", "-c", code, *made], capture_output=True, text=True, encoding="utf-8",
                           timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if "No module named" in r.stderr:
            self.skipTest("no QR reader here")
        self.assertEqual(json.loads(r.stdout), list(self.TEXTS), r.stderr)


if __name__ == "__main__":
    unittest.main()

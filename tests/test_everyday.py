"""The suggested next message, idle questions without a card, a normal share of the PC, and word roles for the voice."""
import re
import sys
import unittest

from tests._kit import ready

ready()
from openjarvis.server import ask_card, fair_share, next_message as nm  # noqa: E402
from openjarvis.speech import word_roles  # noqa: E402
from openjarvis.tools.web_search import WebSearchTool  # noqa: E402


def talk(*said):
    return [{"role": "assistant" if i % 2 else "user", "content": t} for i, t in enumerate(said)]


class NextMessage(unittest.TestCase):
    def test_a_good_guess_is_shown(self):
        self.assertEqual(nm.tidy('{"message": "check if today\'s videos went public."}'), "check if today's videos went public")

    def test_what_must_never_be_suggested(self):
        for t in ("thanks", "ok", "delete all my files", "buy it now", "send it to Dana", "see https://x.y", "is there anything else, sir", "word " * 20):
            self.assertEqual(nm.tidy('{"message": "%s"}' % t), "", t)
        self.assertEqual(nm.tidy('{"message": "show the plan", "finished": true}'), "")
        self.assertEqual(nm.tidy("no json at all"), "")
        self.assertEqual(nm.tidy('{"message": "Show the plan"}', ["show the plan!"]), "", "the same as before")

    def test_nothing_to_guess_while_he_asks_or_works(self):
        self.assertIsNone(nm.question([], "now"))
        self.assertIsNone(nm.question(talk("hi"), "now"))
        self.assertIsNone(nm.question(talk("hi", "```ask\nRed or blue?\n```"), "now"))
        self.assertIn("upload the video", nm.question(talk("upload the video", "Done."), "now")[0])


class IdleQuestions(unittest.TestCase):
    def test_an_offer_is_not_a_choice(self):
        self.assertFalse(ask_card.asks_to_choose("It is prime.\n\nWould you like me to factor it, or shall we move on to something else?"))
        self.assertTrue(ask_card.asks_to_choose("Shall I book the red one or the blue one?"))


class FairShare(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_low_rank_is_lifted_to_normal(self):
        import subprocess
        p = subprocess.Popen([sys.executable, "-I", "-c", "input()"], stdin=subprocess.PIPE, creationflags=0x4000 | 0x08000000)
        try:
            self.assertEqual(fair_share.look(p.pid)["cpu"], 0x4000)
            self.assertTrue(fair_share.raise_to_normal(p.pid))
            self.assertEqual(fair_share.look(p.pid)["cpu"], fair_share.NORMAL_CLASS)
        finally:
            p.communicate(b"\n", timeout=10)


class SpareSearch(unittest.TestCase):
    def test_every_title_keeps_its_own_link(self):
        one = ('<a href="https://r.search.yahoo.com/x/RU=https%3a%2f%2fa.org%2fone/RK=2/"><span>a.org</span><h3>One &amp; <b>only</b></h3></a>'
               '<div class="compText">First text</div>')
        page = one + '<a href="https://z.org/ad">ad</a><h3>People also ask</h3><h3><a href="https://b.org/two">Two</a></h3>' + one
        self.assertEqual(WebSearchTool._yahoo_rows(page), [("One & only", "https://a.org/one", "First text"), ("Two", "https://b.org/two", "")])

    def test_the_newest_news_comes_first(self):
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime
        from types import SimpleNamespace
        from unittest import mock
        now = datetime.now(timezone.utc)
        feed = "".join(f"<item><title>{t}</title><pubDate>{format_datetime(now - timedelta(days=d))}</pubDate></item>"
                       for t, d in (("Second match", 4), ("Third match", 1), ("Old cup", 90), ("First match", 6)))
        with mock.patch("httpx.get", return_value=SimpleNamespace(text=feed)):
            news = WebSearchTool._newest_news("last match")
        self.assertEqual(re.findall(r": (\w+ \w+)$", news, re.M), ["Third match", "Second match", "First match"])
        self.assertTrue(WebSearchTool._RECENT.search("who won the last match"))
        self.assertFalse(WebSearchTool._RECENT.search("how do volcanoes form"))

    def test_a_blocked_file_does_not_end_the_search(self):
        from unittest import mock
        tool = WebSearchTool(engine="duckduckgo")
        with mock.patch.dict(sys.modules, {"ddgs": None}), mock.patch.object(WebSearchTool, "_plain_search", return_value="### Found"):
            self.assertEqual(tool.execute(query="x").content, "### Found")


class WordRoles(unittest.TestCase):
    def test_no_word_is_lost(self):
        for t in ("Good morning, sir. It's 11:32 am.", "He said \"stop\" - and I did...", "3.5% of $40"):
            self.assertEqual("".join(w.text + w.whitespace_ for w in word_roles.split(t)).strip(), t)

    def test_same_spelling_different_role(self):
        tags = {w.text: w.tag_ for w in word_roles.tag(word_roles.split("They record the video"))}
        self.assertTrue(tags["record"].startswith("VB"), tags)
        tags = {w.text: w.tag_ for w in word_roles.tag(word_roles.split("The record is broken"))}
        self.assertTrue(tags["record"].startswith("NN"), tags)


if __name__ == "__main__":
    unittest.main()

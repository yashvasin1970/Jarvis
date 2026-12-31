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

    def test_the_latest_is_searched_with_the_users_words_and_the_date(self):
        from datetime import datetime
        now, old = f"{datetime.now():%B %Y}", datetime.now().year - 2
        own, dated = WebSearchTool.own_words, WebSearchTool._dated
        self.assertEqual(dated("last chess champion"), f"last chess champion {now}")
        self.assertEqual(dated("next launch 2031"), "next launch 2031")
        self.assertEqual(dated("capital of france"), "capital of france")
        self.assertEqual(own(f"last chess champion {old} Gukesh", "who won the last chess championship"), f"who won the last chess championship {now}")
        self.assertEqual(own(f"chess champion {old}", f"who won the chess championship in {old}"), f"chess champion {old}")
        self.assertEqual(own("battle of Panipat 1526 winner", "who won the first battle of panipat"), "battle of Panipat 1526 winner")
        self.assertEqual(own(f"F1 champion {old}", "and who won f1"), f"latest F1 champion {now}")
        topic = WebSearchTool._topic
        self.assertEqual(topic("who won the last india cricket match?"), "india cricket match won")
        self.assertEqual(topic("India cricket last match result who won"), "India cricket match result")
        self.assertEqual(topic("latest isro news"), "isro news")
        self.assertEqual(topic("latest"), "latest")

    def test_the_newest_news_has_the_last_word(self):
        from unittest import mock
        from openjarvis.core.types import ToolResult
        page = ToolResult(tool_name="web_search", content="### Fixtures\n3rd match: upcoming", success=True)
        tool = WebSearchTool(engine="duckduckgo")
        with mock.patch.object(WebSearchTool, "_search", return_value=page), \
                mock.patch.object(WebSearchTool, "_newest_news", return_value="### News\n- 27 Dec 2026: India win the 3rd match"):
            text = tool.execute(query="last match").content
        self.assertTrue(text.startswith("### News") and text.endswith("- 27 Dec 2026: India win the 3rd match"))
        self.assertIn("3rd match: upcoming", text)

    def test_the_agent_hands_the_question_to_the_search(self):
        from datetime import datetime
        from openjarvis.agents.orchestrator import OrchestratorAgent
        from openjarvis.core.types import ToolCall
        old = datetime.now().year - 2
        call = ToolCall(id="1", name="web_search", arguments=f'{{"query": "champion {old}", "max_results": 3}}')
        new = OrchestratorAgent._own_words(call, "who won the last chess championship")
        self.assertIn("who won the last chess championship", new.arguments)
        self.assertIn('"max_results": 3', new.arguments)
        self.assertIn(str(old), call.arguments)              # what the AI asked for stays as it was
        for other in (ToolCall(id="2", name="web_search", arguments="{broken"), ToolCall(id="3", name="calculator", arguments="{}")):
            self.assertIs(OrchestratorAgent._own_words(other, "who won the last one"), other)

    def test_the_screen_is_never_used_unasked(self):
        from openjarvis.agents.orchestrator import OrchestratorAgent
        from openjarvis.core.types import ToolCall
        screen, other = (ToolCall(id="1", name=n, arguments='{"task": "x"}') for n in ("take_over_screen", "open_app"))
        for alone in ("(Automation #1 fired: notepad was opened.) Do this now: say hello", "[Big job 'x', step 1 of 3. Do NOT call big_task.]"):
            self.assertFalse(OrchestratorAgent._not_alone(screen, alone).success)
            self.assertIsNone(OrchestratorAgent._not_alone(other, alone))
        self.assertIsNone(OrchestratorAgent._not_alone(screen, "take over my screen and say hello in Notepad"))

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

"""Question cards: how a question with options A, B, C is read, tidied and shown (or said in sentences)."""
import json
import unittest

from tests._kit import ready

ready()
from openjarvis.server import ask_card as ask  # noqa: E402

BLOCK = """```ask
Can I close the frozen program? The autopilot waits for it.
A. Yes, close it (recommended)
Only that program is closed.
B. No, I'll do it
C. Something else
```"""


class Engine:
    """A made-up AI model that always says the same."""
    def __init__(self, reply):
        self.reply, self.asked = reply, 0

    def generate(self, messages, **k):
        self.asked += 1
        return {"content": self.reply if isinstance(self.reply, str) else json.dumps(self.reply)}


class Cards(unittest.TestCase):
    def test_reads_his_block(self):
        rest, card = ask.take("I had a look.\n\n" + BLOCK)
        self.assertEqual(rest, "I had a look.")
        self.assertEqual(card["question"], "Can I close the frozen program? The autopilot waits for it.")
        self.assertEqual([(o["title"], o["best"]) for o in card["options"]], [("Yes, close it", True), ("No, I'll do it", False)])
        self.assertEqual(ask.take(ask.block(card))[1], card)

    def test_reads_untidy_blocks(self):
        for body in ("**Which size?**\n**A)** M (Recommended)\n**B)** L", "Which size?\n1. M - recommended\n2. L", "Which size?\n- A. M (my pick)\n- B. L"):
            card = ask.take(f"```ask\n{body}\n```")[1]
            self.assertEqual([(o["title"], o["best"]) for o in card["options"]], [("M", True), ("L", False)], body)

    def test_a_block_with_nothing_to_choose_is_normal_text(self):
        self.assertEqual(ask.finish("Fine.\n\n```ask\nIs that all?\nA. Yes\n```", True), "Fine.\n\nIs that all?\nA. Yes")

    def test_normal_answers_stay_as_they_are(self):
        for text in ("Paris.", "Run this:\n\n```python\nask = 1\n```", "1. Boil water\n2. Add tea\n\nEnjoy."):
            self.assertEqual(ask.finish(text, True), text)

    def test_said_in_sentences_where_no_card_can_be_drawn(self):
        said = ask.finish("I had a look.\n\n" + BLOCK, False)
        self.assertNotIn("```", said)
        self.assertIn("A: Yes, close it (recommended). Only that program is closed.", said)

    def test_a_long_message_keeps_its_card(self):
        short = ask.clip("x" * 9000 + "\n\n" + BLOCK, 6000)
        self.assertLessEqual(len(short), 6000)
        self.assertEqual(len(ask.take(short)[1]["options"]), 2)

    def test_options_in_normal_words_become_a_card(self):
        answer = "Both work.\n\nWhich would you like?\n\n- Tea, ready in 3 minutes\n- Coffee, ready in 5 minutes"
        engine = Engine({"from": 2, "question": "Which would you like?", "options": [{"title": "Tea", "detail": "Ready in 3 minutes.", "best": False},
                                                                                    {"title": "Coffee", "detail": "Ready in 5 minutes.", "best": False}]})
        rest, card = ask.take(ask.finish(answer, True, engine))
        self.assertEqual((rest, [o["title"] for o in card["options"]]), ("Both work.", ["Tea", "Coffee"]))
        invented = Engine({"from": 2, "question": "Which?", "options": [{"title": "Lemonade"}, {"title": "Orange juice"}]})
        self.assertEqual(ask.finish(answer, True, invented), answer)
        self.assertEqual(ask.finish(answer, True, Engine("no idea")), answer)
        quiet = Engine({"from": 0})
        self.assertEqual(ask.finish("Done. Anything else, sir?", True, quiet), "Done. Anything else, sir?")
        self.assertEqual(quiet.asked, 0)


if __name__ == "__main__":
    unittest.main()

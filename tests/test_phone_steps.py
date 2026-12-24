"""The phone gets the PC's steps, the answer before its double-check, and one clear ending."""

import asyncio
import json
import unittest

from tests._kit import ready

ready()
try:
    from openjarvis.server import lite_router as lr
except ImportError as exc:                        # the web server's packages are not installed here
    raise unittest.SkipTest(str(exc)) from exc


def said(text, stop=None):
    return ["data: " + json.dumps({"choices": [{"delta": {"content": text}, "finish_reason": stop}]}), ""]


def steps(*names):
    return ["event: steps", "data: " + json.dumps({"steps": [{"text": n, "status": "active"} for n in names]}), ""]


def phone(*parts):
    async def lines():
        for part in parts:
            for line in part:
                yield line

    async def run():
        return [x async for x in lr._with_steps(lines(), float("inf"))]
    out = [x.strip().split("\ndata: ") for x in asyncio.run(run())]
    return [(name.removeprefix("event: "), json.loads(data)) for name, data in out]


class PhoneSteps(unittest.TestCase):
    def test_steps_then_the_answer(self):
        got = phone(steps("Look it up"), said("Let me see"), ["event: content_reset", "data: {}", ""], said("It is "), said("42."),
                    said("", "stop"), ["data: [DONE]"])
        assert [n for n, _ in got] == ["steps", "done"]
        assert got[-1][1]["reply"] == "It is 42."

    def test_answer_is_shown_while_it_is_checked(self):
        got = phone(said("200 km."), steps("Work it out", lr.CHECK), said(" Checked."), said("", "stop"))
        assert [n for n, _ in got] == ["steps", "draft", "done"]
        assert got[1][1]["reply"] == "200 km." and got[2][1]["reply"] == "200 km. Checked."

    def test_errors_and_empty_answers_are_not_shown_as_answers(self):
        assert phone(said("Sorry, an error occurred: x", "stop"))[-1][0] == "failed"
        assert phone(said("", "stop"))[-1][0] == "failed"

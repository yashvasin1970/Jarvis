"""The live checklist: ticks must follow what really happened."""

import unittest

from tests._kit import ready

ready()
from openjarvis.server import answer_plan as ap  # noqa: E402

PLAN = [{"text": "Check the weather", "tools": ["weather_forecast"]}, {"text": "Look up the hills", "tools": ["web_search"]},
        {"text": "Work it out", "tools": []}, {"text": "Write the packing list", "tools": []}]


def look(plan, *events):
    return [(s["text"] or s["tool"], s["status"]) for s in ap.build(plan, [(e + ("", True)[len(e) - 1:]) for e in events])]


class LiveSteps(unittest.TestCase):
    def test_ticks_follow_the_tools(self):
        assert [s for _, s in look(PLAN)] == ["active", "pending", "pending", "pending"]
        assert [s for _, s in look(PLAN, ("tool_start", "weather_forecast"))] == ["active", "pending", "pending", "pending"]
        seen = look(PLAN, ("tool_start", "weather_forecast"), ("tool_end", "weather_forecast"))
        assert [s for _, s in seen] == ["done", "active", "pending", "pending"]
        assert look(PLAN, ("tool_start", "web_search"), ("tool_end", "web_search", False))[1] == ("Look up the hills", "failed")

    def test_steps_not_needed_are_dropped_not_ticked(self):
        seen = look(PLAN, ("tool_start", "weather_forecast"), ("tool_end", "weather_forecast"), ("write",))
        assert seen == [("Check the weather", "done"), ("Work it out", "done"), ("Write the packing list", "active")]

    def test_words_before_another_tool_bring_the_plan_back(self):
        seen = look(PLAN, ("write",), ("reset",), ("tool_start", "web_search"))
        assert seen[1] == ("Look up the hills", "active") and len(seen) == 4

    def test_unplanned_tools_double_check_and_finish(self):
        seen = look(PLAN, ("tool_start", "read_webpage"), ("tool_end", "read_webpage"), ("write",), ("check",))
        assert seen == [("read_webpage", "done"), ("Work it out", "done"), ("Write the packing list", "done"), (ap.CHECK, "active")]
        assert {s for _, s in look(PLAN, ("tool_start", "x"), ("tool_end", "x"), ("finish",))} == {"done"}

    def test_no_list_for_one_quick_tool_but_for_two_or_a_long_one(self):
        one = [("tool_start", "a"), ("tool_end", "a")]
        assert look([], *one) == []
        assert look([], *one, ("tool_start", "b")) == [("a", "done"), ("b", "active"), (ap.WRITE, "pending")]
        seen = look([], ("tool_start", "dev_project"), ("part", "Plan it"), ("part", "Write the files"))
        assert seen == [("dev_project", "active"), ("Plan it", "done"), ("Write the files", "active"), (ap.WRITE, "pending")]

    def test_a_big_tool_nobody_planned_replaces_the_plan(self):
        seen = look(PLAN, ("tool_start", "dev_project"), ("part", "Plan it"))
        assert seen == [("dev_project", "active"), ("Plan it", "active"), ("Write the packing list", "pending")]

    def test_same_tool_twice_and_at_once(self):
        plan = [{"text": "A", "tools": ["web_search"]}, {"text": "B", "tools": ["web_search"]}, {"text": "W", "tools": []}]
        both = [("tool_start", "web_search"), ("tool_start", "web_search")]
        assert [s for _, s in look(plan, *both)] == ["active", "active", "pending"]
        assert [s for _, s in look(plan, *both, ("tool_end", "web_search"), ("tool_end", "web_search"))] == ["done", "done", "active"]

    def test_clean_is_strict(self):
        raw = {"steps": [{"text": "Fly.", "tools": ["teleport"]}, {"text": "Look it up.", "tools": ["web_search", "x"]},
                         {"text": "Think", "tools": []}, {"text": "Think more", "tools": []}, {"text": "Write", "tools": []}, 5]}
        assert ap.clean(raw, {"web_search"}) == [{"text": "Look it up", "tools": ["web_search"]}, {"text": "Think", "tools": []},
                                                 {"text": "Write", "tools": []}]
        assert ap.clean({"steps": []}, set()) == [] == ap.clean([1], set()) == ap.clean({"steps": [{"text": "Only", "tools": []}]}, set())

    def test_greetings_get_no_list(self):
        for q in ("hello, how are you today my friend?", "Good morning Jarvis, thank you so much sir"):
            assert not ap.worth_planning(q), q
        assert ap.worth_planning("hey Jarvis, compare the weather in Ooty and Munnar")

    def test_working_something_out_is_not_called_writing(self):
        raw = {"steps": [{"text": "Calculate the time", "tools": []}, {"text": "Calculate the distance", "tools": []}]}
        assert [s["text"] for s in ap.clean(raw, set())] == ["Calculate the time", ap.WRITE]

    def test_list_is_sent_only_when_it_changes(self):
        sent = []
        live = ap.LiveSteps(sent.append)
        live.event("tool_start", "a")
        live.plan(PLAN)
        live.event("write"), live.event("write")
        live.event("finish")
        n = len(sent)
        live.plan(PLAN)
        assert n == len(sent) and all(a != b for a, b in zip(sent, sent[1:]))


if __name__ == "__main__":
    unittest.main()

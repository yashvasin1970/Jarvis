"""Quiz results from the PC and the phone are kept together (2027-01-02). Made-up results, a temporary folder."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._kit import ready

ready()
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server import memory_map  # noqa: E402


def result(eid="a:0", at=1, right=1, **more):
    return {"id": eid, "topic": "Optics", "at": at, "right": right, "of": 2,
            "qs": [{"q": "One?", "ok": True}, {"q": "Two?", "ok": False}], **more}


class Quiz(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "data" / "memory-quiz.json"
        for name, value in (("DATA", self.file.parent), ("QUIZ", self.file)):
            patch = mock.patch.object(memory_map, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_both_devices_together(self):
        memory_map.merge_quizzes([result("pc:0", 5)])
        log = memory_map.merge_quizzes([result("phone:0", 3), result("pc:0", 5)])
        self.assertEqual([e["id"] for e in log], ["phone:0", "pc:0"])
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8")), log)

    def test_only_real_results(self):
        bad = [None, "x", {}, result(right=3), result(topic=""), result(at="soon"), result(qs=5)]
        self.assertEqual(memory_map.merge_quizzes(bad), [])
        self.assertFalse(self.file.exists())
        self.assertEqual(len(memory_map.merge_quizzes([result(f"c:{i}", i) for i in range(300)] + [])), 300)
        self.assertEqual(memory_map.merge_quizzes([result("new", 999)])[-1]["id"], "new")
        self.assertEqual(len(memory_map.merge_quizzes([])), 300)

    def test_the_address(self):
        app = FastAPI()
        app.include_router(memory_map.router)
        with mock.patch.object(memory_map, "_guard") as guard:
            got = TestClient(app).post("/v1/memory-map/quiz", json={"log": [result()]})
            self.assertEqual(got.json()["log"][0]["topic"], "Optics")
            self.assertEqual(TestClient(app).post("/v1/memory-map/quiz", json=[]).json(), got.json())
            self.assertEqual(guard.call_count, 2)


if __name__ == "__main__":
    unittest.main()

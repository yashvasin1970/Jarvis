"""Memory and safety checks when Windows blocks the compiled openjarvis_rust file (2027-01-02, "HTTP 503").
Everything is made up and in a temporary folder. Where the compiled file loads, both must give the same answers."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._kit import ready

ready()
from openjarvis import _python_backends as plain  # noqa: E402
from openjarvis import _rust_bridge as bridge  # noqa: E402

try:
    NATIVE = bridge.get_rust_module()
except ImportError:
    NATIVE = None
KINDS = [plain] + ([NATIVE] if NATIVE else [])
KEY = "sk-" + "a1" * 12                       # made up
blocked = mock.patch.object(bridge, "get_rust_module", side_effect=ImportError("blocked"))


class WithoutRust(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def memory(self, name="memory.db"):
        from openjarvis.tools.storage.sqlite import SQLiteMemory

        with blocked:
            m = SQLiteMemory(self.folder / name)
        self.assertIsInstance(m._rust_impl, plain.SQLiteMemory)
        return m

    def test_memory(self):
        m = self.memory()
        one = m.store("Medication list for patient Micah", source="health", metadata={"n": 1})
        m.store("keep this manual", source="manual.txt")
        for ask in ("What medications does Micah take?", "MEDICATION", "micah's", "NOT medication AND (", 'a "medication'):
            got = m.retrieve(ask)
            self.assertEqual([(r.content, r.source, r.metadata) for r in got], [("Medication list for patient Micah", "health", {"n": 1})], ask)
            self.assertGreater(got[0].score, 0)
        self.assertEqual(m.retrieve("?!"), [])
        m.replace_source("manual.txt", [("first part", None), ("second part", {"p": 2})])
        self.assertEqual((m.count(), m.retrieve("manual keep")[0].content[-4:], len(m.retrieve("part", top_k=1))), (3, "part", 1))
        self.assertEqual(self.memory().count(), 3)                                  # it really is in the file
        self.assertTrue(m.delete(one))
        self.assertFalse(m.delete(one))
        self.assertEqual(m.retrieve("medication"), [])
        m.clear()
        self.assertEqual(m.count(), 0)

    def test_all_or_nothing(self):
        m = self.memory()
        m.store("old", source="a")
        with self.assertRaises(Exception):
            m._rust_impl.replace_source("a", [("new", None), (None, None)])
        self.assertEqual((m.count(), m.retrieve("old")[0].content), (1, "old"))

    @unittest.skipUnless(NATIVE, "the compiled file is missing or blocked here")
    def test_same_file_both_ways(self):
        path = str(self.folder / "both.db")
        NATIVE.SQLiteMemory(path).store("from the compiled one", "x", None)
        mine = plain.SQLiteMemory(path)
        mine.store("from plain Python", "y")
        self.assertEqual(NATIVE.SQLiteMemory(path).count(), 2)
        a, b = (bridge.retrieval_results_from_json(k.SQLiteMemory(path).retrieve("from plain", 5)) for k in (NATIVE, plain))
        self.assertEqual([(r.content, round(r.score, 9)) for r in a], [(r.content, round(r.score, 9)) for r in b])

    def test_secrets_and_personal_data(self):
        text = f'key {KEY} password = "hunter22" mail a@b.com from 8.8.8.8, version 1.2.3.4.5, 999.1.1.1 card 4111 1111 1111 1111'
        for kind in KINDS:
            secret, pii = kind.SecretScanner(), kind.PIIScanner()
            found = bridge.scan_result_from_json(secret.scan(text)).findings
            self.assertEqual([f.pattern_name for f in found], ["openai_key", "password_assignment"])
            self.assertEqual(text[found[0].start:found[0].end], KEY)
            self.assertNotIn(KEY, secret.redact(text))
            self.assertEqual([f.pattern_name for f in bridge.scan_result_from_json(pii.scan(text)).findings], ["email", "credit_card_visa", "ipv4_address"])
            self.assertEqual(pii.redact("8.8.8.8 and 1.2.3.4.5"), "[REDACTED:ipv4_address] and 1.2.3.4.5")

    def test_permissions(self):
        for kind in KINDS:
            for deny in (False, True):
                p = kind.CapabilityPolicy(default_deny=deny)
                self.assertEqual(p.check("new", "file:read", ""), not deny)
                p.grant("a", "file:*", "C:/ok/*")
                p.deny("a", "file:write")
                self.assertFalse(p.check("a", "file:write", "C:/ok/x"))
                self.assertTrue(p.check("a", "file:read", "C:/ok/x"))
                self.assertEqual(p.check("a", "file:read", "C:/no/x"), not deny)
                self.assertEqual(p.check("a", "code:execute", ""), not deny)

    def test_rate_limit(self):
        for kind in KINDS:
            r = kind.RateLimiter(requests_per_minute=1, burst_size=2)
            self.assertEqual([r.check("a")[0] for _ in range(3)], [True, True, False])
            self.assertTrue(50 < r.check("a")[1] <= 60)
            self.assertTrue(r.check("b")[0])
            r.reset("a")
            self.assertTrue(r.check("a")[0])

    def test_everything_starts(self):
        from openjarvis.security.capabilities import CapabilityPolicy
        from openjarvis.security.rate_limiter import RateLimiter
        from openjarvis.security.scanner import PIIScanner, SecretScanner

        with blocked:
            self.assertEqual(SecretScanner().redact(KEY), "[REDACTED:openai_key]")
            self.assertTrue(PIIScanner().scan("a@b.com").findings)
            self.assertTrue(CapabilityPolicy().check("x", "file:read"))
            self.assertEqual(RateLimiter().check("x"), (True, 0.0))


if __name__ == "__main__":
    unittest.main()

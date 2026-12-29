"""The phone app's copy of memory, notes and email: off unless asked for, and private things stay out."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._kit import ready

ready()
from openjarvis.server import cloud_copy as c  # noqa: E402


def mail(subject, body):
    return c.mail_item(b"7", f"From: A <a@b.example>\r\nSubject: {subject}\r\nDate: Mon, 28 Dec 2026 10:00:00 +0530\r\n"
                             f"Content-Type: text/plain; charset=utf-8\r\n\r\n{body}".encode())


class Private(unittest.TestCase):
    def test_off_unless_turned_on(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(c, "ROOT", Path(d)), mock.patch.object(c, "LITE", Path(d)), \
                mock.patch.object(c, "_post", side_effect=AssertionError("nothing may be sent")):
            self.assertIn("skipped", c.run())
            (Path(d) / "JARVIS-SETTINGS.txt").write_text("CLOUD_COPY=on", encoding="utf-8")
            self.assertIn("skipped", c.run(), "on, but there is no phone app of their own")

    def test_secrets_are_left_out(self):
        for text, gone in (("password: Tiger#99", "Tiger"), ("card 4111 1111 1111 1111", "4111"), ("sk-" + "a1" * 10, "a1a1"), ("id 123456789012", "123456")):
            self.assertNotIn(gone, c.clean(text))
        self.assertEqual(c.clean("the pin is on the board"), "the pin is on the board")

    def test_mails_with_codes_lose_their_text(self):
        for s, b in (("Your OTP 482913", "Use 482913"), ("Login", "Your verification code is 5521"), ("Password reset", "Click here")):
            m = mail(s, b)
            self.assertEqual(m["b"], "")
            self.assertNotIn("482913", m["s"])
        self.assertEqual(mail("Fee", "Pay by 5 January at https://pay.example.com/x?t=abc")["b"], "Pay by 5 January at [link: pay.example.com]")


class Sending(unittest.TestCase):
    def test_only_changes_are_sent_and_a_deleted_copy_stays_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            con = sqlite3.connect(Path(d) / "notes-index.db")
            con.execute("create table files(path, mtime, size, parts, status)")
            con.execute("create table chunks(path, part, text)")
            for name in ("physics.pdf", "my passwords.txt"):
                con.execute("insert into files values (?, 1, 2, 1, 'ok')", ("D:/" + name,))
                con.execute("insert into chunks values (?, 'p. 1', 'Heat flows.')", ("D:/" + name,))
            con.commit()
            con.close()
            there, posts = {"files": {}, "sig": {}}, []

            def post(what, body):
                if what == "state":
                    return dict(there)
                posts.append(body)
                there["files"].update({n["id"]: n["sig"] for n in body.get("notes", [])})
                there["sig"].update({k: body[k]["sig"] for k in ("memory", "mail") if k in body})
                return {"ok": True, "count": {}}
            with mock.patch.object(c, "DATA", Path(d)), mock.patch.object(c, "enabled", return_value=True), mock.patch.object(c, "_post", post), \
                    mock.patch.object(c, "memory", return_value=[{"t": "x"}]), mock.patch.object(c, "mails", return_value=None):
                first = c.run()
                self.assertEqual((first["notes_sent"], first["memory_sent"]), (1, True), "the password file stays here")
                again = c.run()
                self.assertEqual((again["notes_sent"], again["memory_sent"]), (0, False))
                there["off"], n = True, len(posts)
                self.assertIn("skipped", c.run())
                self.assertEqual(len(posts), n)


if __name__ == "__main__":
    unittest.main()

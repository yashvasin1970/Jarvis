"""Pictures and websites (2026-12-30): the picture studio with its spare painter, and make_website with its checks.
No internet and no AI model: their answers are made up. The check in a real browser runs where Microsoft Edge is installed."""
import base64
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from tests._kit import ready

ready()
from openjarvis.tools import jarvis_create  # noqa: E402
from openjarvis.tools import jarvis_website as site  # noqa: E402

ROOT = Path(site.__file__).resolve().parents[4]
_spec = importlib.util.spec_from_file_location("image_tools_server", ROOT / "image-tools" / "image_tools_server.py")
pics = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pics)
EDGE = any(Path(p).exists() for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"))
JPG = b"\xff\xd8\xff\xe0 a picture"
PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Test</title><style>body{margin:0;font:16px sans-serif}</style></head>
<body><header><a href="#menu">Menu</a></header><main><h1>Sunrise</h1><section id="menu"><p>Bread and cakes</p></section></main></body></html>"""


class Folder(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.said = []
        for where, new in ((jarvis_create, {"_desktop": lambda: self.dir, "_say": self.said.append, "_job": lambda *a: None}), (site, {"_open": lambda f: None}),
                           (pics, {"LITE": self.dir / "lite", "LAST_PICTURE": self.dir / "data" / "last.txt", "desktop": lambda: self.dir, "api_key": lambda: "test"})):
            for name, value in new.items():
                p = mock.patch.object(where, name, value)
                p.start()
                self.addCleanup(p.stop)

    def studio(self, answer):
        """The user has a phone app: its cloud answers *answer*; -> what it was asked"""
        (self.dir / "lite").mkdir()
        (self.dir / "lite" / "URL.txt").write_text("https://phone.example", encoding="utf-8")
        (self.dir / "lite" / "ACCESS-CODE.txt").write_text("code", encoding="utf-8")
        asked = []

        def cloud(req, timeout=0):
            asked.append((req.full_url, json.loads(req.data)))
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(json.dumps(answer).encode())
        p = mock.patch.object(pics.urllib.request, "urlopen", cloud)
        p.start()
        self.addCleanup(p.stop)
        return asked


class Pictures(Folder):
    def test_a_filter_or_a_dead_painter_does_not_end_it(self):
        with mock.patch.object(pics, "generate", side_effect=[PermissionError("blocked"), JPG]):
            self.assertIn("Picture created", pics.tool_create_image("a red kite", open=False))
        made = list((self.dir / "Images").glob("*.jpg"))
        self.assertEqual([p.read_bytes() for p in made], [JPG])
        with mock.patch.object(pics, "generate", side_effect=[PermissionError("blocked"), urllib.error.HTTPError("", 410, "", {}, None)]):
            told = pics.tool_create_image("a red kite", open=False)
        self.assertIn("safety filter", told)
        self.assertIn("410", told)

    def test_the_switched_off_models_are_gone(self):
        self.assertFalse([m for m, *_ in pics.MODELS if "flux.1" in m])

    def test_the_studio_paints_and_says_what_is_not_right(self):
        asked = self.studio({"b64": base64.b64encode(JPG).decode(), "note": "the lettering is wrong"})
        with mock.patch.object(pics, "generate", side_effect=AssertionError("not needed")):
            told = pics.tool_create_image("poster: Annual Day", "tall", open=False)
        self.assertIn("the lettering is wrong", told)
        self.assertEqual(asked, [("https://phone.example/api/picture", {"prompt": "poster: Annual Day", "shape": "tall"})])

    def test_a_refusal_of_the_studio_stands(self):
        self.studio({"error": "NOT MADE: a real person"})
        with mock.patch.object(pics, "generate", side_effect=AssertionError("no way round it")):
            self.assertIn("NOT MADE", pics.tool_create_image("something", open=False))

    def test_without_the_cloud_nvidia_is_asked(self):
        self.studio(TimeoutError())
        with mock.patch.object(pics, "generate", return_value=JPG):
            self.assertIn("Picture created", pics.tool_create_image("a red kite", open=False))
            self.assertEqual(pics.paint("a red kite", "wide"), JPG)

    def test_changing_the_last_one(self):
        self.assertIn("no earlier picture", pics.tool_create_image("make it night", change_last=True, open=False))
        with mock.patch.object(pics, "generate", return_value=JPG):
            pics.tool_create_image("a lake", open=False)
        self.assertIn("phone app", pics.tool_create_image("make it night", change_last=True, open=False))


class Suggestions(unittest.TestCase):
    def test_no_number_that_nobody_said(self):
        from openjarvis.server.next_message import tidy

        guess = lambda text, *said: tidy(json.dumps({"finished": False, "message": text}), list(said))  # noqa: E731
        self.assertEqual(guess("phone number is 9876543210"), "")
        self.assertEqual(guess("mail is me@shop.in"), "")
        self.assertEqual(guess("phone number is 98765 43210", "call 9876543210"), "phone number is 98765 43210")
        self.assertEqual(guess("is it open on 12 march 2027"), "is it open on 12 march 2027")


class Pages(Folder):
    def test_replacements(self):
        page, done, bad = site.patch("<a>\n    <b>x</b>\n</a>", "<<<<\n<b>x</b>\n====\n<b>y</b>\n>>>>\n<<<<\nnot there\n====\nz\n>>>>")
        self.assertEqual((page, done, bad), ("<a>\n    <b>y</b>\n</a>", 1, 1))
        self.assertEqual(site.patch("  a {\n    b }\n", "<<<<\na {\nb }\n====\nc\n>>>>")[:2], ("c\n", 1))
        self.assertEqual(site.patch("x x", "<<<<\nx\n====\ny\n>>>>"), ("x x", 0, 1))      # twice there: not guessed

    def test_a_page_is_whole_and_no_hero_fills_every_screen(self):
        page = site.tidy("Here it is:\n" + PAGE.replace("margin:0", "min-height: 100vh") + "\nDone")
        self.assertTrue(page.startswith("<!DOCTYPE html>") and page.endswith("</html>"))
        self.assertIn("min-height: min(88svh, 760px)", page)
        self.assertEqual(site.tidy(page), page)
        with self.assertRaises(RuntimeError):
            site.tidy("<!DOCTYPE html><html><body>cut o")

    def test_nothing_is_made_up(self):
        said = "Sunrise Bakery, bread at Rs 40, call 98400 12345"
        ok = "<p>Bread ₹40, call 98400 12345, open [opening hours]</p><style>.a{width:1234567890px}</style>"
        self.assertEqual(site.invented(ok, said), [])
        found = " ".join(site.invented("<p>Cake ₹ 1,450 since 1987, mail hello@sunrise.in or 90000 11111</p>", said))
        for x in ("1,450", "since 1987", "hello@sunrise.in", "90000 11111"):
            self.assertIn(x, found)
        self.assertEqual(site._placeholders(ok), ["opening hours"])

    def test_one_picture_again_and_again(self):
        self.assertEqual(site.repeats('<img src="images/a.jpg"><img alt="" src="images/a.jpg"><img src="images/b.jpg">'), [])
        self.assertIn("shown 3 times", site.repeats('<img src="images/a.jpg">' * 3)[0])
        self.assertNotIn("2024", site.tidy(PAGE.replace("</main>", "</main><footer>© 2024 Sunrise</footer>")))

    def test_from_the_request_to_the_folder(self):
        brief = {"refuse": "", "name": "Sunrise: Bakery", "pictures": [{"file": "Hero 1", "shape": "round", "prompt": "bread"}, {"file": "hero-1", "prompt": "again"}]}
        answers = iter([json.dumps(brief), PAGE.replace("cakes", "cakes at [price]")])
        with mock.patch.object(site, "_write", lambda *a, **k: next(answers)), mock.patch.object(site, "inspect", return_value=([], [])), \
                mock.patch.object(site, "_tool_file", return_value=mock.Mock(paint=lambda p, s: JPG)):
            folder = site.make("website for Sunrise Bakery")
        self.assertEqual(folder, self.dir / "Jarvis websites" / "Sunrise Bakery")
        self.assertEqual((folder / "images" / "hero-1.jpg").read_bytes(), JPG)
        self.assertIn("price", self.said[0])
        with mock.patch.object(site, "_write", return_value="<<<<\n<h1>Sunrise</h1>\n====\n<h1>Sunset</h1>\n>>>>"), mock.patch.object(site, "inspect", return_value=([], [])):
            site.alter(site._find("the sunrise website"), "call it Sunset")
        self.assertIn("Sunset", (folder / "index.html").read_text(encoding="utf-8"))
        self.assertIn("<h1>Sunrise</h1>", next((folder / "earlier").glob("*.html")).read_text(encoding="utf-8"))
        self.assertIsNone(site._find("karate"))

    def test_a_refusal_leaves_nothing_behind(self):
        with mock.patch.object(site, "_write", return_value='{"refuse": "It copies a bank."}'), self.assertRaises(RuntimeError):
            site.make("a copy of a bank")
        self.assertEqual(site._sites(), [])

    def test_a_repair_that_makes_it_worse_is_taken_back(self):
        (self.dir / "index.html").write_text(PAGE, encoding="utf-8")
        looks = iter([(["one fault"], []), (["one fault", "another"], [])])
        with mock.patch.object(site, "inspect", lambda *a: next(looks)), mock.patch.object(site, "change", return_value=PAGE.replace("Sunrise", "Broken")):
            self.assertEqual(site.finish(self.dir, ""), ["one fault"])
        self.assertEqual((self.dir / "index.html").read_text(encoding="utf-8"), PAGE)

    @unittest.skipUnless(EDGE, "Microsoft Edge is not installed")
    def test_the_check_in_a_real_browser(self):
        (self.dir / "index.html").write_text(PAGE.replace('href="#menu"', 'href="#gone"').replace("<p>Bread", '<img src="images/no.jpg" width="50" height="50" alt=""><p style="width:900px">Wide</p>'
                                             '<p style="color:#fff;background:#fefefe">Nobody can read this</p><p>Bread'), encoding="utf-8")
        faults, shots = site.inspect(self.dir, self.dir)
        found = " | ".join(faults)
        for x in ("phone width (390 px) the page scrolls sideways", "hardly be read", "#gone leads nowhere", "images/no.jpg does not load"):
            self.assertIn(x, found)
        self.assertNotIn("PC width (1280 px) the page scrolls", found)
        (self.dir / "index.html").write_text(PAGE, encoding="utf-8")
        self.assertEqual(site.inspect(self.dir)[0], [])


if __name__ == "__main__":
    unittest.main()

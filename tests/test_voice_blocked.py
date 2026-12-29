"""Jarvis's own voice when Windows blocks a file while the English model is opened: his word reader takes over."""
import sys
import types
import unittest
from unittest import mock

from tests._kit import ready

ready()
from openjarvis.speech import kokoro_tts as k  # noqa: E402

BLOCKED = "DLL load failed while importing _spp: An Application Control policy has blocked this file."


def voice(error):
    """A pretend Kokoro whose English part fails with `error` until spaCy is replaced."""
    en = types.ModuleType("misaki.en")
    en.spacy = "the real one"
    misaki = types.ModuleType("misaki")
    misaki.en = en
    tries = []

    def pipeline(lang_code, model):
        tries.append(lang_code)
        if en.spacy == "the real one":
            raise error
        return "speaks"
    kokoro = types.SimpleNamespace(KPipeline=pipeline, _openjarvis_spacy_error=None)
    backend = k.KokoroTTSBackend()
    with mock.patch.object(k, "_import_kokoro", return_value=kokoro), mock.patch.object(backend, "_ensure_model", return_value=None), \
            mock.patch.dict(sys.modules, {"misaki": misaki, "misaki.en": en}):
        try:
            return backend._ensure_pipeline("b"), tries, en
        except Exception as exc:  # noqa: BLE001
            return exc, tries, en


class Blocked(unittest.TestCase):
    def test_the_word_reader_takes_over(self):
        got, tries, en = voice(ImportError(BLOCKED))
        self.assertEqual((got, len(tries)), ("speaks", 2))
        self.assertEqual(en.spacy.__name__, "word_roles")

    def test_also_when_the_block_is_the_cause_of_another_error(self):
        error = ValueError("the English model could not be opened")
        error.__cause__ = ImportError(BLOCKED)
        self.assertEqual(voice(error)[0], "speaks")

    def test_other_errors_are_not_hidden(self):
        got, tries, _ = voice(ValueError("something else"))
        self.assertIsInstance(got, ValueError)
        self.assertEqual(len(tries), 1)


if __name__ == "__main__":
    unittest.main()

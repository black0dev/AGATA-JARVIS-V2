import os
import tempfile
import unittest
from base64 import b64decode
from pathlib import Path
from unittest.mock import patch

from actions import document_images as sources

PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = []
        self.enterContext(patch.dict(os.environ, {"PEXELS_API_KEY": "test", "PIXABAY_API_KEY": "test"}))

    def service(self, mode):
        return sources.DocumentImages(mode, self.log.append, self.folder)

    def test_web_fallback_and_cache(self):
        def commons(query):
            raise TimeoutError()

        def pexels(query):
            yield b"invalid", "bad"

        def pixabay(query):
            yield PNG, "test credit"

        with patch.multiple(sources, commons=commons, pexels=pexels, pixabay=pixabay):
            path = self.service("web")("Agua")
            self.assertEqual(Path(path).read_bytes(), PNG)
            cached = self.service("web")
            self.assertEqual(cached("agua"), path)
            self.assertEqual(cached.credits[path], "test credit")
            self.assertIn("caché", self.log[-1])

    def test_ai_is_opt_in(self):
        calls = []

        def commons(query):
            return []

        def gemini(query):
            calls.append(query)
            yield PNG, "Gemini"

        with patch.dict(os.environ, {}, clear=True), patch.multiple(sources, commons=commons, gemini=gemini):
            self.assertIsNone(self.service("none")("agua"))
            self.assertIsNone(self.service("web")("agua"))
            self.assertFalse(calls)
            self.assertTrue(self.service("both")("agua"))
            self.assertTrue(self.service("ai")("sol"))
            self.assertEqual(calls, ["agua", "sol"])
            self.assertIsNone(self.service("web")("agua"))

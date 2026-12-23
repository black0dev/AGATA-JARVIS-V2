import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from docx import Document
from pptx import Presentation

from actions import agata_creator as creator
from agent.documents import DocumentJobs


class DocumentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.enterContext(patch.object(creator, "AGATA_FOLDER", self.folder))

        self.ai = self.enterContext(patch.object(creator, "_call_opencode"))
        self.ui = Mock()

    def test_pair(self):
        self.ai.side_effect = ["# Agua\n## Ciclo\nEl agua se evapora.",
                               "## Vapor\n- Evaporación\n---\n## Lluvia\n- Precipitación"]
        result = creator.agata_create({"type": "both", "image_mode": "none", "topic": "Agua/Clima"}, self.ui)
        self.assertEqual(result.count("Listo:"), 2, result)
        self.assertIn("El agua se evapora", self.ai.call_args.args[0])
        doc = Document(next(self.folder.glob("*.docx")))
        self.assertTrue(any("evapora" in p.text for p in doc.paragraphs))
        self.assertEqual(len(Presentation(next(self.folder.glob("*.pptx"))).slides), 4)

    def test_partial(self):
        self.ai.side_effect = ["## Ciclo\nEl agua se evapora.", RuntimeError("sin servicio")]
        result = creator.agata_create({"type": "both", "image_mode": "none", "topic": "Agua"}, self.ui)
        self.assertIn(".docx", result)
        self.assertIn("Error en PPT", result)

    def test_invalid(self):
        for args in ({}, {"topic": "Agua", "type": "pdf"}):
            with self.assertRaises(ValueError):
                creator.agata_create(args, self.ui)
        self.ai.assert_not_called()

    def test_status_and_busy(self):
        from threading import Event
        started, release = Event(), Event()
        jobs = DocumentJobs()

        def create(request, player, report):
            report("Diseñando")
            started.set()
            release.wait(3)
            return "Listo: documento.docx"

        from threading import Thread
        worker = None

        def make_thread(**kwargs):
            nonlocal worker
            worker = Thread(**kwargs)
            return worker

        with patch("agent.documents.Thread", side_effect=make_thread):
            jobs.start({}, create, self.ui)
            self.assertTrue(started.wait(2))
            self.assertEqual(jobs.status, "Diseñando")
            self.assertIn("en curso", jobs.start({}, create, self.ui))
            release.set()
            worker.join(2)
        self.assertFalse(jobs.running)
        self.assertEqual(jobs.status, "Listo: documento.docx")

    def test_reject_corrupt_output(self):
        from agent.documents import run_project
        broken = self.folder / "invalid.docx"
        broken.write_bytes(b"invalid")
        result = run_project({"type": "word", "title": "Agua", "palette": "rosa"},
                             Mock(return_value="Contenido"), {"word": Mock(return_value=broken)},
                             self.ui.write_log)
        self.assertIn("Error en WORD", result)
        self.assertNotIn("Listo:", result)

    def test_retired_model(self):
        error = RuntimeError("retired")
        error.code = 404
        with patch("core.ai_providers.generate_gemini_cli", return_value="[Gemini CLI Error]"), \
             patch("core.config.gemini_generate", side_effect=[error, "Contenido"]) as generate:
            self.assertEqual(creator._call_gemini_fast("Agua"), "Contenido")
            models = [call.kwargs["model"] for call in generate.call_args_list]
            self.assertEqual(models, ["gemini-3.1-flash-lite", "gemini-3.5-flash"])

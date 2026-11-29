import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from traduz.library import Library
from traduz.pdf import PDF, PDFError, paragraphs
from traduz.translation import split_text

from .fixtures import EXAMPLE, scanned_pdf, text_pdf


class TextTests(unittest.TestCase):
    def test_paragraphs_keep_meaningful_hyphens(self):
        self.assertEqual(paragraphs("The blue-green house\r\nby the sea.\n\nA differ\u00ad\nent room."),
                         ["The blue-green house by the sea.", "A different room."])

    def test_split_uses_sentence_boundaries_when_possible(self):
        original = "The house was empty. The sea was quiet. A window was open."
        self.assertEqual(list(split_text(original, 30)),
                         ["The house was empty.", "The sea was quiet.", "A window was open."])

    def test_long_unbroken_text_is_not_truncated(self):
        chunks = list(split_text("x" * 91, 30))
        self.assertEqual([len(chunk) for chunk in chunks], [30, 30, 30, 1])
        self.assertEqual("".join(chunks), "x" * 91)


class PDFTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.path = self.directory / "test.pdf"

    def test_extracts_pages_and_paragraphs_in_order(self):
        self.path.write_bytes(text_pdf(EXAMPLE))
        pdf = PDF(self.path, 2, [])
        self.assertEqual(pdf.pages, 2)
        for number, content in enumerate(EXAMPLE, 1):
            self.assertEqual(pdf.read(number, "en"), content)

    def test_rejects_unreadable_pdf(self):
        self.path.write_bytes(b"%PDF-1.7\ninvalid")
        with self.assertRaisesRegex(PDFError, "íntegro"):
            PDF(self.path, 10, [])

    def test_page_limit(self):
        self.path.write_bytes(text_pdf(EXAMPLE))
        with self.assertRaisesRegex(PDFError, "limite é 1"):
            PDF(self.path, 1, [])

    def test_scanned_pdf_with_tesseract(self):
        if not shutil.which("tesseract") or not shutil.which("pdftoppm"):
            self.skipTest("Tesseract e pdftoppm são opcionais para os testes")
        languages = subprocess.run(["tesseract", "--list-langs"], check=True, capture_output=True, text=True)
        if "eng" not in languages.stdout.splitlines():
            self.skipTest("O modelo de OCR eng não está instalado")
        self.path.write_bytes(scanned_pdf(self.directory))
        self.assertEqual(subprocess.check_output(["pdftotext", str(self.path), "-"]).strip(), b"")
        content = " ".join(PDF(self.path, 10, ["eng"]).read(1, "en"))
        self.assertIn("The blue house is beside the ocean.", content)
        self.assertIn("The children are reading a book.", content)


class LibraryTests(unittest.TestCase):
    def test_restart_keeps_confirmed_pages_and_requeues_job(self):
        with TemporaryDirectory() as directory:
            library = Library(directory)
            library.add("a", "Livro", "auto")
            library.add("b", "Outro livro", "pt")
            self.assertEqual(library.claim()["id"], "a")
            library.set_total("a", 3)
            library.set_detected_source("a", "en")
            library.save_page("a", 1, ["Capítulo"])
            library.save_page("a", 2, [])

            restarted = Library(directory)
            restarted.recover()
            book = restarted.claim()
            self.assertEqual((book["id"], book["detected_source"], book["pages_total"]), ("a", "en", 3))
            self.assertEqual(restarted.completed_pages("a"), {1, 2})
            self.assertEqual(restarted.get("a")["pages_empty"], 1)
            self.assertEqual(list(restarted.read_pages("a")), [(1, ["Capítulo"]), (2, [])])
            self.assertEqual(restarted.claim()["id"], "b")
            self.assertIsNone(restarted.claim())

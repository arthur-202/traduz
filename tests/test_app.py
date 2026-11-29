import json
import os
import shutil
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from traduz.__main__ import Server
from traduz.library import Library, Worker
from traduz.translation import LibreTranslate

from .fixtures import EXAMPLE, text_pdf


class EngineHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.respond([
            {"code": "en", "targets": ["en", "pt"]},
            {"code": "pt", "targets": ["en", "pt"]},
            {"code": "fr", "targets": ["en"]},
        ])

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, data))
        if self.path == "/detect":
            return self.respond([{"language": "en", "confidence": 99}])
        if self.path != "/translate" or (data.get("source"), data.get("target"), data.get("format")) != ("en", "pt", "text"):
            return self.respond({"error": "invalid request"}, 400)
        if self.server.fail_if and any(self.server.fail_if in text for text in data["q"]):
            return self.respond({"error": "temporary error"}, 503)
        if self.server.translation_gate is not None:
            self.server.translation_started.set()
            self.server.translation_gate.wait(10)
        return self.respond({"translatedText": ["Em português: " + text for text in data["q"]]})


def start_server(test, server):
    thread = Thread(target=server.serve_forever)
    thread.start()

    def stop_server():
        server.shutdown()
        thread.join()
        server.server_close()

    test.addCleanup(stop_server)
    return f"http://127.0.0.1:{server.server_port}"


class AppTestBase(unittest.TestCase):
    def setup_app(self, engine_url):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.library = Library(Path(temp.name))
        translator = LibreTranslate(engine_url)
        worker = Worker(self.library, translator, max_pages=4, ocr_languages=[])
        worker.start()
        self.addCleanup(worker.stop)
        self.site = start_server(self, Server(0, self.library, worker, 1024 * 1024))

    def request(self, path, data=None, headers=None, method=None):
        request = Request(self.site + path, data=data, headers=headers or {}, method=method)
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            with error:
                return error.code, error.headers, error.read()

    def upload(self, pdf, name="Livro.pdf", source="auto"):
        query = urlencode({"name": name, "source": source})
        status, _, response = self.request("/api/books?" + query, pdf, {"Content-Type": "application/pdf"})
        self.assertEqual(status, 202, response)
        return json.loads(response)["id"]

    def wait_for_book(self, book_id, status):
        for _ in range(240):
            code, _, response = self.request("/api/books")
            self.assertEqual(code, 200)
            book = next(book for book in json.loads(response)["books"] if book["id"] == book_id)
            if book["status"] == status:
                return book
            if book["status"] in {"ready", "failed"}:
                self.fail(f"Esperado {status}. Encontrado {book}")
            time.sleep(0.1)
        self.fail(f"Processamento não terminou: {book}")


class AppTests(AppTestBase):
    def setUp(self):
        self.engine = ThreadingHTTPServer(("127.0.0.1", 0), EngineHandler)
        self.engine.calls = []
        self.engine.fail_if = ""
        self.engine.translation_gate = None
        self.engine.translation_started = Event()
        self.setup_app(start_server(self, self.engine))

    def test_engine_lists_sources_that_can_translate_to_portuguese(self):
        status, _, response = self.request("/api/engine")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(response), {"languages": ["en", "pt"], "online": True, "max_upload_mb": 1})

    def test_upload_to_reader_and_standalone_download(self):
        pdf = text_pdf([["First page", "<script>alert('book')</script>"], EXAMPLE[1], []])
        book_id = self.upload(pdf, "dir/Leitura & revisão.pdf")
        book = self.wait_for_book(book_id, "ready")
        self.assertEqual((book["title"], book["pages_done"], book["pages_empty"], book["detected_source"]),
                         ("Leitura & revisão", 3, 1, "en"))
        status, headers, html = self.request(f"/livros/{book_id}")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/html")
        page = html.decode()
        self.assertIn("Leitura &amp; revisão", page)
        self.assertIn("Em português: First page", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>", page)
        self.assertIn('href="#pagina-3"', page)
        self.assertIn('id="pagina-3"', page)
        self.assertIn("Página sem texto extraído.", page)
        self.assertIn("<style>", page)
        download_status, download_headers, download_data = self.request(f"/livros/{book_id}/baixar")
        self.assertEqual(download_status, 200)
        self.assertIn("Leitura%20%26%20revis%C3%A3o.html", download_headers["Content-Disposition"])
        self.assertEqual(download_data, html)
        self.assertEqual(sum(path == "/detect" for path, _ in self.engine.calls), 1)

    def test_job_retries_only_untranslated_pages(self):
        self.engine.fail_if = "The Letter"
        book_id = self.upload(text_pdf(EXAMPLE), source="en")
        failed = self.wait_for_book(book_id, "failed")
        self.assertEqual(failed["pages_done"], 1)
        self.assertEqual(failed["retryable"], 1)
        self.assertEqual(self.request(f"/livros/{book_id}")[0], 404)
        self.engine.fail_if = ""
        self.assertEqual(self.request(f"/api/books/{book_id}/retry", b"")[0], 202)
        self.assertEqual(self.wait_for_book(book_id, "ready")["pages_done"], 2)
        self.assertEqual(sum("The House by the Sea" in data["q"] for _, data in self.engine.calls), 1)
        self.assertEqual(self.request(f"/api/books/{book_id}/retry", b"")[0], 409)

    def test_portuguese_passes_through_without_a_translation_call(self):
        book_id = self.upload(text_pdf([["Uma manhã tranquila."]]), source="pt")
        self.wait_for_book(book_id, "ready")
        self.assertIn("Uma manhã tranquila.".encode(), self.request(f"/livros/{book_id}")[2])
        self.assertEqual(self.engine.calls, [])

    def test_invalid_uploads_leave_the_library_empty(self):
        headers = {"Content-Type": "application/pdf"}
        path = "/api/books?name=invalid.pdf"
        self.assertEqual(self.request(path, b"not a PDF", headers)[0], 400)
        self.assertEqual(self.request(path, b"", headers)[0], 400)
        self.assertEqual(self.request(path, b"a" * (1024 * 1024 + 1), headers)[0], 413)
        self.assertEqual(self.request(path, text_pdf(EXAMPLE), {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request(path + "&source=english", text_pdf(EXAMPLE), headers)[0], 400)
        self.assertEqual(json.loads(self.request("/api/books")[2])["books"], [])

    def test_local_host_and_origin_are_enforced(self):
        self.assertEqual(self.request("/api/books", headers={"Host": "example.com"})[0], 403)
        self.assertEqual(self.request("/api/books", text_pdf(EXAMPLE), {
            "Origin": "https://example.com", "Content-Type": "application/pdf",
        })[0], 403)

    def test_empty_or_corrupt_pdf_fails_without_an_html(self):
        for pdf, message in [(text_pdf([[]]), "Nenhum texto"), (b"%PDF-1.7\ninvalid", "íntegro")]:
            with self.subTest(message=message):
                book_id = self.upload(pdf)
                failed = self.wait_for_book(book_id, "failed")
                self.assertIn(message, failed["error"])
                self.assertEqual(failed["retryable"], 0)
                self.assertEqual(self.request(f"/livros/{book_id}/baixar")[0], 404)

    def test_clear_removes_saved_books_and_pages(self):
        ready_id = self.upload(text_pdf([["Uma página traduzida."]]), source="pt")
        self.wait_for_book(ready_id, "ready")
        failed_id = self.upload(b"%PDF-1.7\ninvalid")
        self.wait_for_book(failed_id, "failed")
        ready_dir = self.library.directory(ready_id)
        self.assertTrue((ready_dir / "original.pdf").is_file())
        self.assertTrue((ready_dir / "livro.html").is_file())

        unrelated = self.library.root / "notas.txt"
        unrelated.write_text("Notas do usuário", encoding="utf-8")
        status, _, _ = self.request("/api/books", headers={"Origin": "https://example.com"}, method="DELETE")
        self.assertEqual(status, 403)
        self.assertTrue(ready_dir.is_dir())

        status, _, response = self.request("/api/books", headers={"Origin": self.site}, method="DELETE")
        self.assertEqual((status, json.loads(response)), (200, {"removed": 2}))
        self.assertEqual(json.loads(self.request("/api/books")[2])["books"], [])
        self.assertEqual(self.request(f"/livros/{ready_id}/baixar")[0], 404)
        self.assertFalse(ready_dir.exists())
        self.assertFalse(self.library.directory(failed_id).exists())
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "Notas do usuário")
        with self.library.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pages").fetchone()[0], 0)
        self.assertEqual(json.loads(self.request("/api/books", method="DELETE")[2]), {"removed": 0})

    def test_clear_cancels_processing_and_queued_books(self):
        gate = Event()
        self.addCleanup(gate.set)
        self.engine.translation_gate = gate
        active_id = self.upload(text_pdf(EXAMPLE), source="en")
        self.assertTrue(self.engine.translation_started.wait(5))
        queued_id = self.upload(text_pdf([["Próximo livro."]]), source="pt")
        self.assertEqual(self.library.get(queued_id)["status"], "queued")

        status, _, response = self.request("/api/books", method="DELETE")
        self.assertEqual((status, json.loads(response)), (200, {"removed": 2}))
        gate.set()

        new_id = self.upload(text_pdf([["Nova leitura."]]), source="pt")
        self.wait_for_book(new_id, "ready")
        self.assertIsNone(self.library.get(active_id))
        self.assertIsNone(self.library.get(queued_id))
        self.assertFalse(self.library.directory(active_id).exists())
        self.assertFalse(self.library.directory(queued_id).exists())

    def test_clear_can_retry_files_it_could_not_remove(self):
        book_id = self.upload(text_pdf([["Livro de teste."]]), source="pt")
        self.wait_for_book(book_id, "ready")

        with (patch.object(shutil, "rmtree", side_effect=PermissionError("sem permissão")),
              self.assertLogs("traduz.library", level="ERROR")):
            status, _, response = self.request("/api/books", method="DELETE")

        self.assertEqual(status, 500)
        self.assertIn("Alguns livros não puderam", json.loads(response)["error"])
        self.assertEqual(self.library.get(book_id)["status"], "deleting")
        self.assertEqual(self.request(f"/livros/{book_id}")[0], 404)
        self.assertEqual(self.request("/api/books", method="DELETE")[0], 200)
        self.assertIsNone(self.library.get(book_id))
        self.assertFalse(self.library.directory(book_id).exists())


@unittest.skipUnless(os.getenv("TRADUZ_TEST_ENGINE_URL"), "Motor real opcional")
class LiveTranslationTest(AppTestBase):
    def test_english_book_is_translated_to_portuguese(self):
        self.setup_app(os.environ["TRADUZ_TEST_ENGINE_URL"])
        book_id = self.upload(text_pdf(EXAMPLE))
        result = self.wait_for_book(book_id, "ready")
        self.assertEqual((result["detected_source"], result["pages_done"]), ("en", 2))
        page = self.request(f"/livros/{book_id}")[2].decode().lower()
        self.assertIn("casa", page)
        self.assertIn("carta", page)
        self.assertIn("janela", page)
        self.assertNotIn("The sea was quiet".lower(), page)

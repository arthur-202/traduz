import json
import logging
import re
import shutil
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Lock, Thread

from .pdf import PDF, PDFError
from .reader import write_reader
from .translation import TranslationError


LOG = logging.getLogger(__name__)
BOOK_ID = r"[a-f0-9]{32}"
SUMMARY = """
    SELECT books.*,
           (SELECT count(*) FROM pages WHERE book_id = books.id) AS pages_done,
           (SELECT count(*) FROM pages WHERE book_id = books.id AND empty = 1) AS pages_empty
    FROM books
"""


class Library:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database = self.root / "library.sqlite3"
        self.files_lock = Lock()
        with self.connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS books (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    detected_source TEXT,
                    status TEXT NOT NULL DEFAULT 'queued',
                    pages_total INTEGER,
                    error TEXT,
                    retryable INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pages (
                    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                    number INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    empty INTEGER NOT NULL,
                    PRIMARY KEY (book_id, number)
                );
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def directory(self, book_id):
        return self.root / book_id

    def add(self, book_id, title, source):
        with self.connect() as db:
            db.execute(
                "INSERT INTO books (id, title, source, created_at) VALUES (?, ?, ?, ?)",
                (book_id, title, source, datetime.now(UTC).isoformat(timespec="seconds")),
            )

    def books(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute(SUMMARY + " ORDER BY books.rowid DESC")]

    def get(self, book_id):
        with self.connect() as db:
            row = db.execute(SUMMARY + " WHERE books.id = ?", (book_id,)).fetchone()
            return dict(row) if row else None

    def clear(self):
        with self.files_lock:
            with self.connect() as db:
                # Bloqueia novos resultados antes de remover os arquivos dos livros.
                books = db.execute("UPDATE books SET status = 'deleting' RETURNING id").fetchall()

            removed = []
            for book in books:
                book_id = book["id"]
                if not re.fullmatch(BOOK_ID, book_id):
                    LOG.error("Identificador inválido na limpeza da biblioteca: %r", book_id)
                    continue
                directory = self.directory(book_id)
                try:
                    if directory.is_symlink():
                        directory.unlink()
                    else:
                        shutil.rmtree(directory)
                except FileNotFoundError:
                    pass
                except OSError:
                    LOG.exception("Não foi possível apagar os arquivos de %s", book_id)
                    continue
                removed.append((book_id,))

            with self.connect() as db:
                db.execute("PRAGMA secure_delete = ON")
                db.executemany("DELETE FROM books WHERE id = ?", removed)
            return len(removed), len(books) - len(removed)

    def is_processing(self, book_id):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM books WHERE id = ? AND status = 'processing'", (book_id,)).fetchone() is not None

    def retry(self, book_id):
        with self.connect() as db:
            updated = db.execute("""
                UPDATE books SET status = 'queued', error = NULL, retryable = 0
                WHERE id = ? AND status = 'failed' AND retryable = 1
            """, (book_id,))
            return updated.rowcount == 1

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE books SET status = 'queued' WHERE status = 'processing'")

    def claim(self):
        with self.connect() as db:
            row = db.execute("""
                UPDATE books SET status = 'processing'
                WHERE rowid = (SELECT rowid FROM books WHERE status = 'queued' ORDER BY rowid LIMIT 1)
                RETURNING *
            """).fetchone()
            return dict(row) if row else None

    def set_total(self, book_id, total):
        with self.connect() as db:
            db.execute("UPDATE books SET pages_total = ? WHERE id = ? AND status = 'processing'", (total, book_id))

    def set_detected_source(self, book_id, source):
        with self.connect() as db:
            db.execute("UPDATE books SET detected_source = ? WHERE id = ? AND status = 'processing'", (source, book_id))

    def save_page(self, book_id, number, content):
        with self.connect() as db:
            saved = db.execute("""
                INSERT INTO pages (book_id, number, content, empty)
                SELECT id, ?, ?, ? FROM books WHERE id = ? AND status = 'processing'
            """, (number, json.dumps(content, ensure_ascii=False), int(not content), book_id))
            return saved.rowcount == 1

    def completed_pages(self, book_id):
        with self.connect() as db:
            return {row["number"] for row in db.execute("SELECT number FROM pages WHERE book_id = ?", (book_id,))}

    def read_pages(self, book_id):
        with self.connect() as db:
            for row in db.execute("SELECT number, content FROM pages WHERE book_id = ? ORDER BY number", (book_id,)):
                yield row["number"], json.loads(row["content"])

    def finish(self, book_id, error=None, retryable=False):
        with self.connect() as db:
            db.execute(
                "UPDATE books SET status = ?, error = ?, retryable = ? WHERE id = ? AND status = 'processing'",
                ("failed" if error else "ready", error, int(retryable), book_id),
            )


def has_letters(text):
    return any(character.isalpha() for character in text)


class Worker:
    def __init__(self, library, translator, max_pages, ocr_languages):
        self.library = library
        self.translator = translator
        self.max_pages = max_pages
        self.ocr_languages = ocr_languages
        self.stopping = Event()
        self.wake = Event()
        self.thread = Thread(target=self.run, name="traduz-worker")

    def start(self):
        self.library.recover()
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        self.thread.join()

    def is_cancelled(self, book_id):
        return self.stopping.is_set() or not self.library.is_processing(book_id)

    def run(self):
        while not self.stopping.is_set():
            self.wake.clear()
            book = self.library.claim()
            if not book:
                self.wake.wait(timeout=2)
                continue
            try:
                self.process(book)
            except PDFError as error:
                self.library.finish(book["id"], str(error))
            except TranslationError as error:
                self.library.finish(book["id"], str(error), retryable=True)
            except Exception:
                LOG.exception("Erro no processamento de %s", book["id"])
                self.library.finish(book["id"], "O processamento falhou. Consulte o terminal do Traduz.", retryable=True)

    def process(self, book):
        book_id = book["id"]
        directory = self.library.directory(book_id)
        pdf = PDF(directory / "original.pdf", self.max_pages, self.ocr_languages)
        self.library.set_total(book_id, pdf.pages)
        done = self.library.completed_pages(book_id)
        source = book["detected_source"] or book["source"]
        prefetched = {}

        for number in range(1, pdf.pages + 1):
            if self.is_cancelled(book_id):
                return
            if number in done:
                continue
            content = prefetched.pop(number) if number in prefetched else pdf.read(number, source)
            if source == "auto" and any(map(has_letters, content)):
                sample = "\n".join(content)
                for following in range(number + 1, min(number + 4, pdf.pages + 1)):
                    if len(sample) >= 350:
                        break
                    if self.is_cancelled(book_id):
                        return
                    if following not in done:
                        prefetched[following] = pdf.read(following, source)
                        sample += "\n" + "\n".join(prefetched[following])
                if self.is_cancelled(book_id):
                    return
                source = self.translator.detect(sample)
                self.library.set_detected_source(book_id, source)
            if any(map(has_letters, content)):
                if self.is_cancelled(book_id):
                    return
                content = self.translator.translate(content, source)
            if not self.library.save_page(book_id, number, content):
                return

        with self.library.files_lock:
            summary = self.library.get(book_id)
            if not summary or summary["status"] != "processing":
                return
            if summary["pages_empty"] == pdf.pages:
                raise PDFError("Nenhum texto foi encontrado. Para PDFs digitalizados, instale o Tesseract e o idioma de origem e envie o arquivo novamente.")

            write_reader(directory / "livro.html", summary, self.library.read_pages(book_id))
            self.library.finish(book_id)

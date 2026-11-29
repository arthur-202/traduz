import argparse
import fcntl
import json
import logging
import os
import re
import shutil
import signal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from .library import BOOK_ID, Library, Worker
from .translation import LANGUAGE_CODE, TARGET, LibreTranslate, TranslationError


LOG = logging.getLogger("traduz")
WEB = Path(__file__).with_name("web")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
BOOK_ROUTE = re.compile(rf"/livros/({BOOK_ID})(/baixar)?")
RETRY_ROUTE = re.compile(rf"/api/books/({BOOK_ID})/retry")


class UploadError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Server(ThreadingHTTPServer):
    def __init__(self, port, library, worker, max_upload):
        super().__init__(("127.0.0.1", port), Handler)
        self.library = library
        self.worker = worker
        self.max_upload = max_upload
        self.hosts = {f"{host}:{self.server_port}" for host in ("127.0.0.1", "localhost")}
        if self.server_port == 80:
            self.hosts.update(("127.0.0.1", "localhost"))


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(30)
        super().setup()

    def log_message(self, message, *args):
        LOG.debug(message, *args)

    def _headers(self, status, content_type, length, *, reader=False, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        styles = "'unsafe-inline'" if reader else "'self'"
        script = "'none'" if reader else "'self'"
        self.send_header("Content-Security-Policy", (
            f"default-src 'none'; style-src {styles}; script-src {script}; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        ))
        if attachment:
            self.send_header("Content-Disposition", f"attachment; filename=livro.html; filename*=UTF-8''{quote(attachment, safe='')}")
        self.end_headers()

    def _json(self, status, value):
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(data))
        self.wfile.write(data)

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _file(self, path, content_type, *, reader=False, attachment=None):
        try:
            stream = path.open("rb")
        except FileNotFoundError:
            self._error(HTTPStatus.NOT_FOUND, "Arquivo não encontrado.")
            return
        with stream:
            self._headers(HTTPStatus.OK, content_type, os.fstat(stream.fileno()).st_size, reader=reader, attachment=attachment)
            shutil.copyfileobj(stream, self.wfile)

    def _local_request(self, *, write=False):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        if host not in self.server.hosts or (write and origin and origin != f"http://{host}"):
            self._error(HTTPStatus.FORBIDDEN, "Acesse o Traduz pelo endereço local indicado no terminal.")
            return False
        return True

    def do_GET(self):
        if not self._local_request():
            return
        path = urlsplit(self.path).path
        if path in STATIC:
            filename, content_type = STATIC[path]
            self._file(WEB / filename, content_type)
        elif path == "/api/books":
            self._json(HTTPStatus.OK, {"books": self.server.library.books()})
        elif path == "/api/engine":
            try:
                languages = self.server.worker.translator.languages()
                online = any(language != TARGET for language in languages)
            except TranslationError:
                languages, online = [], False
            self._json(HTTPStatus.OK, {
                "languages": sorted(set(languages) | {TARGET}), "online": online,
                "max_upload_mb": self.server.max_upload // (1024 * 1024),
            })
        elif match := BOOK_ROUTE.fullmatch(path):
            self._read_book(*match.groups())
        else:
            self._error(HTTPStatus.NOT_FOUND, "Endereço não encontrado.")

    def _read_book(self, book_id, download):
        book = self.server.library.get(book_id)
        if not book or book["status"] != "ready":
            self._error(HTTPStatus.NOT_FOUND, "Livro indisponível para leitura.")
            return
        path = self.server.library.directory(book_id) / "livro.html"
        self._file(path, "text/html; charset=utf-8", reader=True,
                   attachment=f"{book['title']}.html" if download else None)

    def do_POST(self):
        if not self._local_request(write=True):
            return
        url = urlsplit(self.path)
        if url.path == "/api/books":
            try:
                book_id = self._upload(parse_qs(url.query))
            except UploadError as error:
                self._error(error.status, str(error))
                return
            self.server.worker.wake.set()
            self._json(HTTPStatus.ACCEPTED, {"id": book_id})
        elif match := RETRY_ROUTE.fullmatch(url.path):
            if self.server.library.retry(match[1]):
                self.server.worker.wake.set()
                self._json(HTTPStatus.ACCEPTED, {"id": match[1]})
            else:
                self._error(HTTPStatus.CONFLICT, "O livro não está disponível para nova tentativa.")
        else:
            self._error(HTTPStatus.NOT_FOUND, "Endereço não encontrado.")

    def do_DELETE(self):
        if not self._local_request(write=True):
            return
        if urlsplit(self.path).path != "/api/books":
            self._error(HTTPStatus.NOT_FOUND, "Endereço não encontrado.")
            return

        removed, pending = self.server.library.clear()
        if pending:
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Alguns livros não puderam ser apagados. Tente novamente ou confira as permissões do diretório de saída.")
        else:
            self._json(HTTPStatus.OK, {"removed": removed})

    def _upload(self, parameters):
        if self.headers.get_content_type() != "application/pdf":
            raise UploadError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Selecione um arquivo PDF.")
        length = self.headers.get("Content-Length", "")
        try:
            size = int(length)
        except ValueError as error:
            raise UploadError(HTTPStatus.LENGTH_REQUIRED, "Não foi possível determinar o tamanho do PDF.") from error
        if size <= 0:
            raise UploadError(HTTPStatus.BAD_REQUEST, "O arquivo está vazio.")
        if size > self.server.max_upload:
            limit = self.server.max_upload // (1024 * 1024)
            raise UploadError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, f"O PDF ultrapassa o limite de {limit} MB.")

        prefix = self.rfile.read(min(size, 1024))
        if not re.search(rb"%PDF-\d\.\d", prefix):
            raise UploadError(HTTPStatus.BAD_REQUEST, "O conteúdo do arquivo não é um PDF válido.")
        source = parameters.get("source", ["auto"])[0]
        if source != "auto" and not LANGUAGE_CODE.fullmatch(source):
            raise UploadError(HTTPStatus.BAD_REQUEST, "Idioma de origem inválido.")
        name = parameters.get("name", ["Livro"])[0].replace("\\", "/").rsplit("/", 1)[-1]
        title = re.sub(r"\.pdf$", "", name, flags=re.IGNORECASE)
        title = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", title).split())[:160] or "Livro"

        library = self.server.library
        book_id = uuid4().hex
        directory = library.directory(book_id)
        with TemporaryFile(dir=library.root) as staged:
            staged.write(prefix)
            remaining = size - len(prefix)
            while remaining:
                chunk = self.rfile.read(min(remaining, 128 * 1024))
                if not chunk:
                    raise UploadError(HTTPStatus.BAD_REQUEST, "O envio do PDF foi interrompido.")
                staged.write(chunk)
                remaining -= len(chunk)
            staged.seek(0)

            with library.files_lock:
                directory.mkdir(mode=0o700)
                try:
                    with (directory / "original.pdf").open("wb") as pdf:
                        shutil.copyfileobj(staged, pdf)
                    library.add(book_id, title, source)
                except BaseException:
                    shutil.rmtree(directory)
                    raise
        return book_id


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("informe um número maior que zero")
    return number


def main():
    parser = argparse.ArgumentParser(description="Traduz livros em PDF para português e gera um leitor HTML.")
    parser.add_argument("--port", type=positive, default=os.getenv("TRADUZ_PORT", "8080"))
    parser.add_argument("--data-dir", type=Path, default=os.getenv("TRADUZ_DATA_DIR", "output"))
    parser.add_argument("--max-upload-mb", type=positive, default=os.getenv("TRADUZ_MAX_UPLOAD_MB", "50"))
    parser.add_argument("--max-pages", type=positive, default=os.getenv("TRADUZ_MAX_PAGES", "1500"))
    parser.add_argument("--engine-url", default=os.getenv("TRADUZ_ENGINE_URL", "http://127.0.0.1:5000"))
    parser.add_argument("--engine-char-limit", type=positive, default=os.getenv("TRADUZ_ENGINE_CHAR_LIMIT", "1800"))
    args = parser.parse_args()
    if args.port > 65535:
        parser.error("a porta precisa estar entre 1 e 65535")
    engine = urlsplit(args.engine_url)
    if engine.scheme not in {"http", "https"} or not engine.hostname or engine.query or engine.fragment:
        parser.error("informe uma URL HTTP ou HTTPS do LibreTranslate sem consulta ou fragmento")
    if not shutil.which("pdfinfo") or not shutil.which("pdftotext"):
        parser.error("instale o Poppler. No Ubuntu e Debian, o pacote é poppler-utils")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    os.umask(0o077)
    args.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (args.data_dir / ".traduz.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("já existe uma instância usando este diretório de saída")
        library = Library(args.data_dir)
        translator = LibreTranslate(args.engine_url, os.getenv("TRADUZ_ENGINE_API_KEY", ""), args.engine_char_limit)
        ocr = os.getenv("TRADUZ_OCR_LANGS", "eng+por+spa+fra+deu+ita").split("+")
        worker = Worker(library, translator, args.max_pages, ocr)
        with Server(args.port, library, worker, args.max_upload_mb * 1024 * 1024) as server:
            worker.start()
            try:
                signal.signal(signal.SIGTERM, signal.default_int_handler)
                LOG.info("Traduz disponível em http://127.0.0.1:%s. Pressione Ctrl+C para parar.", server.server_port)
                server.serve_forever()
            except KeyboardInterrupt:
                LOG.info("Encerrando o Traduz.")
            finally:
                worker.stop()


if __name__ == "__main__":
    main()

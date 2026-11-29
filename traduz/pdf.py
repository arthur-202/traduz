import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree


class PDFError(Exception):
    pass


OCR_CODES = {
    "ar": "ara", "cs": "ces", "da": "dan", "de": "deu", "el": "ell",
    "en": "eng", "es": "spa", "fr": "fra", "hi": "hin", "id": "ind",
    "it": "ita", "ja": "jpn", "ko": "kor", "nl": "nld", "pl": "pol",
    "pt": "por", "ru": "rus", "sv": "swe", "tr": "tur", "uk": "ukr",
    "zh": "chi_sim", "zh-Hans": "chi_sim", "zh-Hant": "chi_tra",
}


def _run(command):
    try:
        return subprocess.run(
            command, capture_output=True, timeout=90, check=False,
            encoding="utf-8", errors="replace", env={**os.environ, "LC_ALL": "C"},
        )
    except subprocess.TimeoutExpired as error:
        raise PDFError("O processamento de uma página excedeu o tempo limite.") from error


def paragraphs(text):
    text = re.sub(r"\u00ad[ \t]*\n[ \t]*", "", text.replace("\r\n", "\n"))
    text = text.replace("\u00ad", "").replace("\x00", "")
    return [" ".join(block.split()) for block in re.split(r"\n\s*\n", text) if block.strip()]


def text_blocks(xml):
    document = ElementTree.fromstring(xml)
    blocks = []
    for block in document.iterfind(".//{*}block"):
        lines = [" ".join(word.text or "" for word in line) for line in block]
        blocks.extend(paragraphs("\n".join(lines)))
    return blocks


class PDF:
    def __init__(self, path, max_pages, ocr_languages):
        self.path = path
        self.ocr_languages = ocr_languages
        self.installed_ocr = None
        result = _run(["pdfinfo", str(path)])
        if "password" in result.stderr.lower():
            raise PDFError("O PDF exige uma senha. Envie uma cópia desbloqueada.")
        pages = re.search(r"^Pages:\s+(\d+)\s*$", result.stdout, re.MULTILINE)
        if result.returncode or not pages or int(pages[1]) == 0:
            raise PDFError("Não foi possível abrir o PDF. Verifique se o arquivo está íntegro.")
        self.pages = int(pages[1])
        if self.pages > max_pages:
            raise PDFError(f"O PDF tem {self.pages} páginas. O limite é {max_pages} páginas.")

    def read(self, number, source):
        page_range = ["-f", str(number), "-l", str(number)]
        command = ["pdftotext", *page_range, "-enc", "UTF-8"]
        result = _run([*command, "-bbox-layout", str(self.path), "-"])
        if result.returncode:
            raise PDFError(f"Não foi possível extrair o texto da página {number}.")

        try:
            content = text_blocks(result.stdout)
        except ElementTree.ParseError:
            result = _run([*command, "-nopgbrk", str(self.path), "-"])
            if result.returncode:
                raise PDFError(f"Não foi possível extrair o texto da página {number}.")
            content = paragraphs(result.stdout)
        if any(character.isalpha() for block in content for character in block):
            return content

        ocr_text = self._ocr(page_range, source)
        return paragraphs(ocr_text) or content

    def _ocr(self, page_range, source):
        if self.installed_ocr is None:
            self.installed_ocr = set()
            if shutil.which("tesseract") and shutil.which("pdftoppm"):
                result = _run(["tesseract", "--list-langs"])
                if not result.returncode:
                    self.installed_ocr = set(result.stdout.splitlines()[1:])

        code = OCR_CODES.get(source, OCR_CODES.get(source.split("-")[0]))
        models = [code] if code in self.installed_ocr else [
            model for model in self.ocr_languages if model in self.installed_ocr
        ]
        if not models:
            return ""

        with TemporaryDirectory(prefix="traduz-ocr-") as directory:
            image = Path(directory) / "page"
            rendered = _run([
                "pdftoppm", *page_range, "-singlefile", "-scale-to", "2600", "-png",
                str(self.path), str(image),
            ])
            if rendered.returncode:
                raise PDFError(f"Não foi possível preparar a página {page_range[1]} para OCR.")
            result = _run(["tesseract", str(image.with_suffix(".png")), "stdout", "-l", "+".join(models)])
            if result.returncode:
                raise PDFError(f"Falha no OCR da página {page_range[1]}. Verifique os idiomas do Tesseract.")
            return result.stdout

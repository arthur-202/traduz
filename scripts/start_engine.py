import json
import os
import sys
from errno import EADDRINUSE
from http.client import HTTPConnection, HTTPException
from importlib.util import find_spec
from pathlib import Path


HOST = "127.0.0.1"
PORT = 5000
LANGUAGES = "en,es,pt"


def reuse_default_engine():
    connection = HTTPConnection(HOST, PORT, timeout=1)
    try:
        connection.request("GET", "/languages")
        with connection.getresponse() as response:
            if response.status != 200:
                return False
            languages = json.loads(response.read(64 * 1024))
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        connection.close()

    if not isinstance(languages, list):
        return False
    sources = {
        item["code"] for item in languages
        if isinstance(item, dict) and item.get("code") in ("en", "es")
        and isinstance(item.get("targets"), list) and "pt" in item["targets"]
    }
    if sources != {"en", "es"}:
        return False
    print(f"O LibreTranslate já está disponível em http://{HOST}:{PORT}.")
    return True


def start_engine():
    if find_spec("libretranslate") is None:
        raise SystemExit("Instale o motor com .venv/bin/python -m pip install -r requirements-engine.txt")

    cache = Path(__file__).resolve().parents[1] / ".models"
    os.environ.update({
        "XDG_DATA_HOME": str(cache / "data"),
        "XDG_CONFIG_HOME": str(cache / "config"),
        "XDG_CACHE_HOME": str(cache / "cache"),
    })
    os.environ.setdefault("ARGOS_INTRA_THREADS", "2")

    from minisbd import models

    models.cache_dir = str(cache / "minisbd")

    from libretranslate.main import main as start_libretranslate

    sys.argv[1:1] = ["--host", HOST, "--port", str(PORT), "--load-only", LANGUAGES, "--disable-web-ui"]
    start_libretranslate()


def main():
    can_reuse = len(sys.argv) == 1
    if can_reuse and reuse_default_engine():
        return

    try:
        start_engine()
    except OSError as error:
        if error.errno != EADDRINUSE:
            raise
        if not can_reuse or not reuse_default_engine():
            raise SystemExit(
                "A porta escolhida já está em uso. Encerre o serviço que a ocupa ou escolha outra com --port. "
                "Se trocar a porta, atualize TRADUZ_ENGINE_URL ao iniciar o Traduz."
            ) from None


if __name__ == "__main__":
    main()

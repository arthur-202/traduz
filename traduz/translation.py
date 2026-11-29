import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


LANGUAGE_CODE = re.compile(r"[a-z]{2,3}(?:-[a-zA-Z0-9]{2,8}){0,2}")
TARGET = "pt"


class TranslationError(Exception):
    pass


def split_text(text, limit):
    """Prefere fim de frase, depois espaço, ao dividir um parágrafo extenso."""
    while len(text) > limit:
        sentences = list(re.finditer(r"[.!?…。！？](?:[\"'”’»])?(?:\s+|(?<=[。！？]))", text[:limit]))
        sentence_end = sentences[-1].end() if sentences else 0
        space_end = text.rfind(" ", 0, limit + 1)
        boundary = sentence_end if sentence_end >= limit // 2 else space_end
        if boundary <= 0:
            boundary = limit
        yield text[:boundary].strip()
        text = text[boundary:].strip()
    if text:
        yield text


class LibreTranslate:
    def __init__(self, url, api_key="", char_limit=1800):
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.char_limit = char_limit

    def _request(self, endpoint, payload=None, timeout=90):
        data = None
        if payload is not None:
            if self.api_key:
                payload = {**payload, "api_key": self.api_key}
            data = json.dumps(payload).encode("utf-8")
        request = Request(
            self.url + endpoint, data=data,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            with error:
                status = error.code
            if status in (401, 403):
                raise TranslationError("O LibreTranslate recusou o acesso. Confira a chave da API.") from error
            if status == 429:
                raise TranslationError("O LibreTranslate atingiu o limite de requisições. Tente novamente mais tarde.") from error
            if status == 400:
                raise TranslationError("O LibreTranslate recusou o texto. Confira os idiomas e o limite de caracteres do motor.") from error
            raise TranslationError(f"O LibreTranslate retornou um erro HTTP {status}.") from error
        except (URLError, TimeoutError, ConnectionError) as error:
            raise TranslationError("Não foi possível acessar o LibreTranslate. Verifique se o motor está em execução.") from error
        except (ValueError, UnicodeError) as error:
            raise TranslationError("O LibreTranslate retornou uma resposta inválida.") from error

    def languages(self):
        payload = self._request("/languages", timeout=5)
        if not isinstance(payload, list):
            raise TranslationError("O LibreTranslate retornou uma lista de idiomas inválida.")
        return sorted({
            item["code"] for item in payload
            if isinstance(item, dict) and isinstance(item.get("code"), str)
            and LANGUAGE_CODE.fullmatch(item["code"])
            and (item["code"] == TARGET or isinstance(item.get("targets"), list) and TARGET in item["targets"])
        })

    def detect(self, sample):
        payload = self._request("/detect", {"q": sample[:self.char_limit]})
        if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
            raise TranslationError("Não foi possível identificar o idioma. Envie o PDF escolhendo o idioma de origem.")
        source = payload[0].get("language")
        if source not in self.languages():
            raise TranslationError("O idioma detectado não está disponível para tradução. Escolha o idioma de origem ou instale o modelo correspondente.")
        return source

    def translate(self, paragraphs, source):
        if source == TARGET:
            return paragraphs

        # Envia trechos em lotes pequenos e recompõe os parágrafos depois.
        chunks = [list(split_text(paragraph, self.char_limit)) for paragraph in paragraphs]
        translatable = [
            (parts, index) for parts in chunks for index, part in enumerate(parts)
            if any(character.isalpha() for character in part)
        ]
        for start in range(0, len(translatable), 4):
            batch = translatable[start:start + 4]
            texts = [parts[index] for parts, index in batch]
            payload = self._request("/translate", {
                "q": texts, "source": source, "target": TARGET, "format": "text",
            })
            translated = payload.get("translatedText") if isinstance(payload, dict) else None
            if (not isinstance(translated, list) or len(translated) != len(batch)
                    or any(not isinstance(text, str) or not text.strip() for text in translated)):
                raise TranslationError("O LibreTranslate retornou uma tradução incompleta.")
            for (parts, index), text in zip(batch, translated, strict=True):
                parts[index] = text.strip()
        return [" ".join(parts) for parts in chunks]

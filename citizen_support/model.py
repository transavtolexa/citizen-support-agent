"""Model configuration and OpenAI-compatible chat-completions adapter."""

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from .config import ROOT


DEFAULT_LOCAL_MODEL = ROOT / ".models/qwen2.5-0.5b-instruct-4bit"


def _local_model_path() -> Path:
    return Path(os.getenv("CITIZEN_LOCAL_MODEL", str(DEFAULT_LOCAL_MODEL))).expanduser()


def default_mode() -> str:
    explicit = os.getenv("CITIZEN_MODEL_MODE", "").strip().lower()
    if explicit:
        return explicit
    configured = os.getenv("CITIZEN_API_BASE") or os.getenv("CITIZEN_LOCAL_MODEL")
    if configured or (_local_model_path() / "config.json").is_file():
        return "llm"
    return "baseline"


class Model(Protocol):
    name: str

    def complete(self, system: str, user: str, *, max_tokens: int = 120) -> str: ...


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ChatModel:
    def __init__(self, base_url: str, name: str, key: str | None):
        url = urlsplit(base_url)
        if not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("Укажите корректный CITIZEN_API_BASE, например http://127.0.0.1:11434/v1.")
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("Удалённый API должен использовать HTTPS.")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.name = name
        self.key = key
        self._opener = urllib.request.build_opener(_RejectRedirects())

    def complete(self, system: str, user: str, *, max_tokens: int = 120) -> str:
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        body = json.dumps({
            "model": self.name,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "max_tokens": max_tokens,
        }).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, headers=headers)
        try:
            with self._opener.open(request, timeout=30) as response:
                result = json.load(response)
            content = result["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("Пустой ответ модели.")
            return content.strip()
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"API модели вернул HTTP {error.code}.") from None
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            raise RuntimeError("API модели недоступен или вернул нераспознанный ответ.") from None


def configure_model() -> Model:
    base_url = os.getenv("CITIZEN_API_BASE")
    if base_url:
        name = os.getenv("CITIZEN_MODEL_NAME", "").strip()
        if not name:
            raise ValueError("Укажите CITIZEN_MODEL_NAME для выбранного API.")
        return ChatModel(base_url, name, os.getenv("CITIZEN_API_KEY"))
    from .local_model import LocalModel

    return LocalModel(_local_model_path())

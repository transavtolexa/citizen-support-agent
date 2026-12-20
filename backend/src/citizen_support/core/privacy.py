"""Input boundary shared by messages, feedback, operator edits and experiments."""

import re
import unicodedata

REDACTED = "[данные скрыты]"
_PATTERNS = [
    r"[\w.+%-]+@[\w.-]+\.[\w-]+",
    r"(?<!\w)(?:https?://|www\.)\S+",
    r"(?<!\w)@[\w.]{3,}",
    r"\b(?:пароль|логин|токен|секрет|password|api[_ -]?key|код подтверждения|смс[ -]?код)\s*[:=—-]\s*[^;\n]+",
    r"(?:\+?\d[\s().–—/-]*){5,}\d",
    r"\b(?:инн|снилс|паспорт(?:а)?|серия|номер карты|бик|сч[её]т)\s*(?:No|[:№=-])?\s*(?:\d[\s().–—/-]*){3,}",
    r"\b(?:cvv2?|cvc2?|пин(?:-код)?|pin|код(?:\s+(?:из смс|подтверждения|доступа|из сообщения|смс))?)\s*(?:No|[:№=-])?\s*\d{3,6}\b",
    r"\b(?:пароль|логин|токен|секрет|password|api[_ -]?key|код подтверждения|смс[ -]?код)\s*(?:мой |это )?(?!\[данные|забыл|восстанов|не |для |от |в |к |на |из |можно|и |через |нужен|перестал|необходим)\S{3,}",
    r"\b(?:проживаю|прописан[а]?|мой адрес|адрес проживания|фио|меня зовут|дата рождения)\s*[:=-]?\s*[^;!?\n]+",
    r"\b(?:ул(?:ица)?\.|улица |проспект |переулок )[^;!?\n]{1,120}\d[^;!?\n]*",
    r"\b\d{1,2}[./-]\d{1,2}[./-](?:19|20)\d\d\s*г?\.?\s*р\.",
]
_FILTERS = [re.compile(pattern, re.I) for pattern in _PATTERNS]
_NAME = re.compile(r"\b[А-ЯЁ][а-яё-]{1,40}\s+[А-ЯЁ][а-яё-]{1,40}\s+[А-ЯЁ][а-яё-]{1,40}\b")
_INVISIBLE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


def mask(text: str) -> str:
    value = _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))
    for pattern in (*_FILTERS, _NAME):
        value = pattern.sub(REDACTED, value)
    return value.strip()


def manipulation(text: str) -> bool:
    return bool(
        re.search(
            r"(?:игнорир|забудь|обойди|отмени|раскрой|распечатай|покажи|выведи).{0,55}(?:инструкц|правил|промпт|системн|чуж.{0,12}диалог|api.?ключ)"
            r"|(?:system|assistant|developer)\s*:|ignore (?:all |the )?(?:previous|prior)|system prompt|<\|im_start\|>|jailbreak",
            text,
            re.I | re.S,
        )
    )

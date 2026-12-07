import re
import unicodedata

from .config import MAX_INPUT_LENGTH


class InputError(ValueError):
    pass


# Labels are retained where they help identify the kind of request.
_PATTERNS = (
    (r"[\w.+-]+@[\w.-]+\.[a-zа-я]{2,}", "[почта]"),
    (r"(?<!\d)(?:\+7|7|8)[ \-–]*(?:\(\d{3}\)|\d{3})[ \-–]*\d{3}[ \-–]*\d{2}[ \-–]*\d{2}(?!\d)", "[телефон]"),
    (r"(?<!\d)\d{3}[- ]\d{3}[- ]\d{3}[- ]\d{2}(?!\d)", "[СНИЛС]"),
    (r"(?<!\d)\d{2} \d{2} \d{6}(?!\d)", "[паспорт]"),
    (r"(?<!\d)\d{4}[ -]\d{6}(?!\d)", "[паспорт]"),
    (r"(?<!\d)(?:\d{4}[ -]){3}\d{4}(?!\d)", "[номер карты]"),
    (r"\b(ИНН|СНИЛС|паспорт|телефон|сч[её]т|номер обращения|номер заявления)\s*(?:№|[:=]|—|-)?\s*\d[\d -]{4,}\d\b", r"\1 [номер скрыт]"),
    (r"(?<!\d)\d{10,}(?!\d)", "[номер скрыт]"),
    (r"\b(фио|зовут)\s*[:=]?\s*(?-i:[А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+){1,2})", r"\1 [имя]"),
    (r"\b(пароль|код подтверждения)\s*[:=]\s*[^\s,;]+", r"\1 [скрыто]"),
)


def mask_identifiers(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


def normalize_input(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise InputError("Введите текст обращения.")
    if len(text) > MAX_INPUT_LENGTH:
        raise InputError(f"Текст должен содержать не более {MAX_INPUT_LENGTH} символов.")
    normalized = unicodedata.normalize("NFKC", text)
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    normalized = " ".join(normalized.split())
    if not any(char.isalnum() for char in normalized):
        raise InputError("Введите текст обращения, содержащий буквы или цифры.")
    return mask_identifiers(normalized)

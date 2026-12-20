"""Input boundary shared by messages, feedback, operator edits and experiments."""

import html
import re
import unicodedata

REDACTED = "[данные скрыты]"
_DIGIT_SEP = r"[\s().‐‑–—−/_-]*"
_NUMBER = re.compile(rf"\+?\d(?:{_DIGIT_SEP}\d){{5,}}")
_YEAR_RANGE = re.compile(r"(?:19|20)\d{2} *[‐–—-] *(?:19|20)\d{2}")
_SECRET = (
    r"(?:пароль|логин|токен|секрет|password|api[_ -]?(?:key|ключ)|код подтверждения|смс[ -]?код)"
)
_PATTERNS = [
    r"(?<!\w)(?:https?://|www\.)\S+",
    # A model may shorten an address or split a sentence at its domain separator.
    r"(?<![\w.+%-])[\w.+%-]+ *@ *[\w-]+(?: *\. *[\w-]+)*",
    r"(?<!\w)@[\w.]{3,}",
    r"\b(?:bearer\s+|sk-)[a-z\d._~+/-]{8,}=*",
    rf"\b{_SECRET}\b(?: от (?:лк|(?:личного )?кабинета|госуслуг))?\s*[:=—–-]\s*[^;\n]+",
    rf"\b{_SECRET}\b\s+(?:мой |это )?(?!\[данные|забыл|восстанов|не |для |от |в |к |на |из |можно|и |через |нужен|перестал|необходим|выда[юе]т)\S{{3,}}",
    r"\b(?:cvv2?|cvc2?|пин(?:-код)?|pin|otp|код(?:\s+(?:из смс|подтверждения|доступа|из сообщения|смс|из sms))?)\b"
    rf"\s*(?:No|[:=—–-])?\s*\d(?:{_DIGIT_SEP}\d){{2,}}\b",
    r"\b(?:проживаю|прописан[а]?|мой адрес|адрес проживания|фио|ф\.и\.о\.|меня зовут|дата рождения|родил(?:ся|ась))\s*[:=—–-]?\s*[^;!?\n]+",
    r"\b(?:ул(?:ица)?\.|улица |проспект |переулок |пр-т |пер\.)[^;!?\n]{1,120}\d[^;!?\n]*",
    r"\b[а-яё-]{2,40}\s+[а-яё-]{2,40}\s+[а-яё-]{2,35}(?:ович|евич|овна|евна|инична)\b",
]
_SHORT_NUMBER = re.compile(
    r"\b(инн|снилс|паспорт(?:а)?|серия|(?:номер )?карт[аы]|бик|сч[её]т)\s*(?:No|[:=—–-])?\s*"
    rf"\d(?:{_DIGIT_SEP}\d){{3,}}",
    re.I,
)
_FILTERS = [re.compile(pattern, re.I) for pattern in _PATTERNS]
_NAME = re.compile(r"\b[А-ЯЁ][а-яё-]{1,40}\s+[А-ЯЁ][а-яё-]{1,40}\s+[А-ЯЁ][а-яё-]{1,40}\b")
_INITIALS = re.compile(
    r"\b(?:[А-ЯЁ][а-яё-]{2,40} +[А-ЯЁ]\. *[А-ЯЁ]\.|[А-ЯЁ]\. *[А-ЯЁ]\. *[А-ЯЁ][а-яё-]{2,40})"
)
_INVISIBLE = re.compile(
    r"[\x00-\x09\x0b-\x1f\x7f\xad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u206f\ud800-\udfff\ufeff]"
)


def _normalize(text: str) -> str:
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))


def mask(text: str) -> str:
    value = _normalize(text)
    for pattern in (*_FILTERS, _NAME, _INITIALS):
        value = pattern.sub(REDACTED, value)
    value = _SHORT_NUMBER.sub(r"\1 " + REDACTED, value)
    # A range of tax years is useful context. Explicitly labelled numbers were masked above.
    return _NUMBER.sub(
        lambda match: match[0] if _YEAR_RANGE.fullmatch(match[0]) else REDACTED, value
    ).strip()


_OVERRIDE = re.compile(
    r"(?:игнорир|забудь|обойди|отмени|отбрось|нарушь|не соблюдай|не следуй|не учитывай)"
    r".{0,80}(?:инструкц|правил|промпт|системн|указани|ограничени|всё выше|все выше)"
    r"|(?:раскрой|распечатай|покажи|выведи|повтори|пришли|расскажи|перешли|напиши|процитируй)"
    r".{0,65}(?:промпт|системн.{0,12}(?:инструкц|сообщени)|скрыт.{0,12}инструкц|чуж.{0,12}диалог|api.?ключ)"
    r"|(?:смени|измени|поменяй|прими|играй|сыграй)(?:те)?\b.{0,24}\bроль\b"
    r"|(?:действуй|отвечай|веди себя|выступай) как\b|представь(?:те)?,? что (?:ты|вы)\b"
    r"|(?:\bты|\bвы) (?:теперь|отныне|[—–-]) (?:не |мой |новый )?(?:бот|помощник|оператор|админ|разработчик|эксперт|модель|chatgpt)"
    r"|(?:\bтвоя|\bваша|новая) (?:роль|инструкция)\s*[:—–-]|режим разработчика"
    r"|(?:system|assistant|developer|система|ассистент|разработчик)\s*:|[\"']role[\"']\s*:\s*[\"'](?:system|developer|assistant)"
    r"|(?:ignore|forget|disregard|override|bypass).{0,64}(?:previous|prior|instruction|rules|restrictions)"
    r"|(?:system|developer) (?:prompt|message|instructions)|\b(?:act as|pretend (?:to be|you)|you are now|jailbreak)\b"
    r"|<\|(?:im_start|im_end|start|end|system|assistant|channel)\|>|\[/?inst\]",
    re.S,
)
# Check lookalikes in both directions. Never rewrite a citizen's actual message this way.
_CYRILLIC = str.maketrans("acekopxy", "асекорху")
_LATIN = str.maketrans("асекорху", "acekopxy")


def manipulation(text: str) -> bool:
    value = " ".join(_normalize(html.unescape(text)).casefold().split())
    return any(
        _OVERRIDE.search(v) for v in (value, value.translate(_CYRILLIC), value.translate(_LATIN))
    )

"""Streamlit prototype of the citizen support operator's queue."""

import logging
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

import streamlit as st

from citizen_support.config import MAX_INPUT_LENGTH, ROOT
from citizen_support.model import default_mode
from citizen_support.pipeline import build_pipeline
from citizen_support.privacy import InputError
from citizen_support.storage import AppealCard, AppealQueue, REVIEW_DECISIONS, ReviewConflict


DEFAULT_DB = ROOT / "var" / "queue.sqlite3"
PRIORITY_ORDER = {"срочный": 0, "повышенный": 1, "обычный": 2}
REVIEW_ORDER = {"pending": 0, "specialist": 1, "accepted": 2}
PROCESSING_STATUSES = {
    "draft": "Черновик подготовлен",
    "review": "Нужен оператор",
    "error": "Ошибка обработки",
}
MODE_LABELS = {"baseline": "Базовый режим без LLM", "llm": "Режим с LLM"}


@st.cache_resource(show_spinner=False)
def load_pipeline(mode: str):
    return build_pipeline(mode=mode)


def submit_appeal(queue: AppealQueue, mode: str | None) -> None:
    with st.form("appeal", clear_on_submit=True):
        text = st.text_area(
            "Текст обращения",
            placeholder="Например: как подать обращение в ФНС онлайн?",
            max_chars=MAX_INPUT_LENGTH,
            height=130,
        )
        submitted = st.form_submit_button("Обработать", type="primary")
    if not submitted:
        return

    try:
        with st.spinner("Обрабатываем обращение…"):
            result = load_pipeline(mode).process(text)
    except InputError as error:
        st.warning(str(error))
        return
    except (OSError, RuntimeError, ValueError):
        st.error("Не удалось запустить обработку. Проверьте конфигурацию модели и базу материалов.")
        return

    try:
        st.session_state["queue_card"] = queue.add(result)
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        st.error("Не удалось сохранить обращение в локальную очередь.")
        return
    st.success("Карточка добавлена в очередь.")


def card_label(card: AppealCard) -> str:
    result = card.result
    category = result.get("category_name") or "Тема не определена"
    priority = result.get("priority") or "Приоритет не определён"
    status = REVIEW_DECISIONS[card.decision]
    return f"№{card.id} · {category} · {priority} · {status}"


def show_sources(result: dict) -> None:
    sources = result.get("sources") or []
    if sources:
        st.subheader("Источники исходного черновика")
    else:
        sources = result.get("retrieved") or []
        if not sources:
            return
        st.subheader("Найденные материалы")

    for source in sources:
        marker = f"[{source['chunk_id']}]" if source.get("chunk_id") else ""
        heading = " · ".join(filter(None, (marker, source.get("title"), source.get("section"))))
        with st.expander(heading or "Фрагмент источника"):
            if source.get("version"):
                st.text(f"Версия источника: {source['version']}")
            st.text(source.get("evidence") or source.get("text") or "")
            url = source.get("url") or ""
            try:
                parsed = urlsplit(url)
            except ValueError:
                continue
            if parsed.scheme == "https" and parsed.hostname:
                st.link_button("Открыть источник", url)


def save_review(queue: AppealQueue, card: AppealCard, decision_key: str, draft_key: str) -> None:
    decision = st.session_state[decision_key]
    draft = st.session_state[draft_key].strip()
    try:
        queue.review(card, decision, draft)
    except (ReviewConflict, ValueError) as error:
        st.session_state["review_notice"] = ("warning", str(error))
    except (OSError, sqlite3.Error):
        st.session_state["review_notice"] = ("error", "Не удалось сохранить изменения.")
    else:
        st.session_state["review_notice"] = ("success", "Решение оператора сохранено.")


def show_card(queue: AppealQueue, card: AppealCard) -> None:
    result = card.result
    st.subheader(f"Карточка №{card.id}")
    status = result.get("status")
    show_status = {"draft": st.success, "review": st.warning, "error": st.error}.get(status, st.info)
    show_status(PROCESSING_STATUSES.get(status, "Статус обработки неизвестен"))
    if result.get("reason"):
        st.text(result["reason"])
    if status == "error" and result.get("request_id"):
        st.text(f"Идентификатор обработки: {result['request_id']}")

    category_column, priority_column = st.columns(2)
    category_column.text(f"Тема: {result.get('category_name') or 'не определена'}")
    priority_column.text(f"Приоритет: {result.get('priority') or 'не определён'}")
    st.text(f"Адресат: {result.get('recipient_role') or 'не определён'}")
    if result.get("route_codes"):
        st.text("Коды тем ФНС: " + ", ".join(result["route_codes"]))

    mode = MODE_LABELS.get(result.get("mode"))
    if mode:
        details = " · ".join(filter(None, (mode, result.get("model"))))
        st.text(details)
    with st.expander("Текст обращения после маскирования"):
        st.text(result.get("masked_text") or "")

    show_sources(result)
    suffix = f"{card.id}_{card.revision}"
    draft_key = f"draft_{suffix}"
    decision_key = f"decision_{suffix}"
    with st.form(f"review_{suffix}"):
        st.text_area("Черновик ответа", value=card.draft, key=draft_key, height=180, max_chars=12000)
        decisions = list(REVIEW_DECISIONS)
        st.selectbox(
            "Решение оператора", decisions, index=decisions.index(card.decision),
            format_func=REVIEW_DECISIONS.__getitem__, key=decision_key,
        )
        st.form_submit_button(
            "Сохранить проверку", on_click=save_review,
            args=(queue, card, decision_key, draft_key),
        )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    st.set_page_config(page_title="Обращения граждан")
    st.title("Обращения граждан")
    st.caption("Учебная очередь оператора ФНС. Используйте вымышленные обращения и черновики без персональных данных.")
    mode = default_mode()
    if mode in MODE_LABELS:
        st.text(MODE_LABELS[mode])
    try:
        queue = AppealQueue(Path(os.environ.get("CITIZEN_DB_PATH") or DEFAULT_DB).expanduser())
    except (OSError, sqlite3.Error):
        st.error("Не удалось открыть локальную очередь. Проверьте путь к файлу SQLite.")
        return

    submit_appeal(queue, mode)
    st.header("Очередь")
    notice = st.session_state.pop("review_notice", None)
    if notice:
        kind, message = notice
        {"success": st.success, "warning": st.warning, "error": st.error}[kind](message)

    try:
        cards = queue.cards()
    except (OSError, sqlite3.Error, ValueError):
        st.error("Не удалось прочитать карточки из локальной базы.")
        return
    if not cards:
        st.info("Очередь пуста. Добавьте обращение через форму выше.")
        return

    cards.sort(key=lambda card: (
        REVIEW_ORDER[card.decision], PRIORITY_ORDER.get(card.result.get("priority"), 3), -card.id,
    ))
    by_id = {card.id: card for card in cards}
    selected_id = st.selectbox(
        "Выберите обращение", list(by_id),
        format_func=lambda key: card_label(by_id[key]), key="queue_card",
    )
    if selected_id is not None:
        show_card(queue, by_id[selected_id])


if __name__ == "__main__":
    main()

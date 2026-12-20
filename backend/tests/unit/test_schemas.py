import pytest
from pydantic import ValidationError

from citizen_support.core.schemas import Draft, Source


def test_reject_foreign_url_and_unsubstantiated_draft() -> None:
    with pytest.raises(ValidationError):
        Source(
            source_id="1",
            document_id="a",
            title="ФНС",
            section="",
            version="v1",
            excerpt="...",
            url="https://www.nalog.gov.ru.example.org/",
        )
    with pytest.raises(ValidationError):
        Draft(status="READY", text="ответ", reason=None)

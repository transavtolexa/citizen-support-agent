from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from citizen_support.storage import AppealQueue, ReviewConflict


class AppealQueueTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "queue.sqlite3"
        self.queue = AppealQueue(self.path)

    def test_persists_masked_appeal_and_separate_review(self):
        card_id = self.queue.add({
            "masked_text": "ИНН [номер скрыт]",
            "raw_text": "ИНН 123456789012",
            "status": "draft",
            "draft": "Первый черновик",
        })
        card, = self.queue.cards()
        self.assertEqual(card.id, card_id)
        self.assertEqual(card.result["masked_text"], "ИНН [номер скрыт]")
        self.assertNotIn("raw_text", card.result)
        self.assertEqual(card.decision, "pending")

        self.queue.review(card, "accepted", "Уточнённый черновик")

        saved, = AppealQueue(self.path).cards()
        self.assertEqual(saved.result["draft"], "Первый черновик")
        self.assertEqual(saved.draft, "Уточнённый черновик")
        self.assertEqual(saved.decision, "accepted")
        self.assertIsNotNone(saved.reviewed_at)

    def test_cannot_overwrite_a_newer_review_or_accept_a_blank_draft(self):
        self.queue.add({"masked_text": "Нужна помощь", "status": "review"})
        card, = self.queue.cards()
        with self.assertRaises(ValueError):
            self.queue.review(card, "accepted", " ")
        self.queue.review(card, "specialist", "")
        with self.assertRaises(ReviewConflict):
            self.queue.review(card, "accepted", "Устаревший черновик")

        saved, = self.queue.cards()
        self.assertEqual(saved.decision, "specialist")
        self.assertEqual(saved.revision, 1)

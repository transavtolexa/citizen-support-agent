import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from citizen_support.integrations import budget


def test_atomic_limit_includes_inflight_and_failed_calls(tmp_path):
    path = tmp_path / "ledger"
    budget.reserve(path, budget.GPT)

    def attempt(_):
        try:
            return budget.reserve(path, budget.GPT)
        except budget.BudgetError:
            return None

    with ThreadPoolExecutor(4) as pool:
        tickets = [ticket for ticket in pool.map(attempt, range(50)) if ticket]
    assert 0 < len(tickets) < 50
    with closing(sqlite3.connect(path)) as db:
        held, n = db.execute("SELECT sum(reserved), count(*) FROM charges").fetchone()
        assert held <= budget.LIMIT and n == len(tickets) + 1
    budget.settle(path, tickets[0], 0, 0, 10)
    assert attempt(0) is None
    budget.settle(path, tickets[0], 1000, 50, 20)
    assert attempt(0) is not None


def test_embedding_invoice_and_unpriced_request(tmp_path):
    path = tmp_path / "ledger"
    with pytest.raises(budget.BudgetError):
        budget.reserve(path, "unknown")
    with pytest.raises(budget.BudgetError):
        budget.reserve(path, budget.QWEN, 33)
    ticket = budget.reserve(path, budget.QWEN, 4)
    budget.settle(path, ticket, 10_000, 0, 42)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT actual, elapsed_ms FROM charges").fetchone() == (8540000, 42)

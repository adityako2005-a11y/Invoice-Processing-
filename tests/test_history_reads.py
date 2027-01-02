"""The history is read from the database once for each page. Offline."""

import pytest

from apkit import storage
from interface import data
from test_stage_4 import app, process as process_on_screen  # noqa: F401


@pytest.fixture
def reads(monkeypatch):
    made, real = [], storage.list_results
    monkeypatch.setattr(storage, "list_results", lambda *a: made.append(1) or real(*a))
    return made


@pytest.mark.parametrize("page", ["process", "review_queue", "invoices", "orders", "suppliers", "dashboard", "settings"])
def test_each_page_reads_it_once(app, reads, page):  # noqa: F811
    app.run()
    reads.clear()
    app.switch_page(f"app_pages/{page}.py").run()
    assert not app.exception and len(reads) == 1


def test_a_new_result_shows_at_once(app, reads):  # noqa: F811
    process_on_screen(app, "01_clean_laptops.pdf")
    assert app.session_state["_history"][1][0]["run_id"] == app.session_state["result"]["run_id"]


def test_parts_that_redraw_together_share_a_read(reads, monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DEFAULT_DB", tmp_path / "runs.db")
    now, state = [100.0], {}
    monkeypatch.setattr(data.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(data.st, "session_state", state)
    data.start()
    data.history(), data.history()
    assert len(reads) == 1
    now[0] += 5  # the next round: two parts, one just after the other
    data.refresh(), data.history(), data.refresh(), data.history()
    assert len(reads) == 2

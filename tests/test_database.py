"""The same storage behaviour from SQLite and PostgreSQL.

The PostgreSQL half runs only if TEST_DATABASE_URL names a server where databases may be created, never the real one.
"""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from apkit import database, inbox, refdata, storage
from apkit.mailbox import Email
from apkit.pipeline import process
from interface import data, documents
from test_stage_3 import ROOT, SAMPLES, reader, run
from test_stage_4 import app, html, pick, process as process_on_screen  # noqa: F401

SERVER = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(params=["sqlite", "postgres"])
def db(request, tmp_path, monkeypatch):
    if request.param == "sqlite":
        place = tmp_path / "t.db"
    elif not SERVER:
        pytest.skip("TEST_DATABASE_URL is not set")
    else:
        name = f"test_{uuid.uuid4().hex}"
        with psycopg.connect(SERVER, autocommit=True) as server:
            server.execute(f"CREATE DATABASE {name}")
        place = SERVER.rpartition("/")[0] + f"/{name}"
    monkeypatch.setattr(storage, "DEFAULT_DB", place)
    yield place
    if pool := database._pools.pop(place, None):
        pool.close()
        with psycopg.connect(SERVER, autocommit=True) as server:
            server.execute(f"DROP DATABASE {name}")


def test_addresses():
    assert database.address(" postgres://u:p@h/d?sslmode=require ") == "postgresql://u:p@h/d?sslmode=require"
    assert database.address("postgresql+psycopg://h/d") == "postgresql://h/d"
    for bad in ("mysql://h/d", "runs.db", ""):
        with pytest.raises(ValueError):
            database.address(bad)


def test_runs(db):
    first = run(db, "01_clean_laptops.pdf", SAMPLES["01_clean_laptops.pdf"])
    again = run(db, "04_duplicate_resent.pdf", SAMPLES["04_duplicate_resent.pdf"])
    assert (first["status"], again["status"]) == ("approved", "rejected")
    assert [r["run_id"][-4:] for r in storage.list_results(db)] == ["0002", "0001"]
    seq, _ = storage.create_run("x", "y", db)
    storage.discard(seq, db)
    assert storage.create_run("x", "y", db)[0] == seq == 3  # the number was freed
    storage.clear(db)
    assert storage.list_results(db) == [] and storage.create_run("x", "y", db)[0] == 4


def test_two_copies_at_once_are_not_both_approved(db):
    name = "01_clean_laptops.pdf"
    with ThreadPoolExecutor(4) as workers:
        results = list(workers.map(lambda _: run(db, name, SAMPLES[name])["status"], range(4)))
    assert sorted(results) == ["approved", "rejected", "rejected", "rejected"]
    assert len({r["run_id"] for r in storage.list_results(db)}) == 4


def test_a_failure_saves_nothing(db):
    seq, _ = storage.create_run("x", "y", db)
    with pytest.raises(RuntimeError), database.locked(db) as ledger:
        storage.write(ledger, seq, {"run_id": "RUN-1"})
        raise RuntimeError
    assert storage.list_results(db) == []


def test_email_records(db):
    content = (ROOT / "samples" / "01_clean_laptops.pdf").read_bytes()
    mail = Email("a@b.example", "", "Odd \0 subject \ud800", "2026-12-27T00:00:00+00:00", [("a.pdf", content), ("b.pdf", content)])
    assert inbox.record("k", mail, None, documents.save, db) and not inbox.record("k", mail, None, documents.save, db)
    inbox.work(documents.find, documents.save, db, classify=lambda _: None,
               run=lambda name, pdf, **options: process(name, pdf, extract=reader(SAMPLES["01_clean_laptops.pdf"]), **options))
    email, = inbox.emails(db)
    assert [f["state"] for f in email["files"]] == ["processed", "skipped"]


def test_pdfs_and_the_uploaded_spreadsheet(db):
    one, two = documents.save(b"%PDF one"), documents.save(b"%PDF two")
    documents.save(b"%PDF one")
    assert documents.find(one) == b"%PDF one" and documents.find("0" * 64) is None
    documents.clear(keep={two})
    assert documents.find(one) is None and documents.find(two) == b"%PDF two"
    if database.is_postgres(db):
        assert not documents.FOLDER.exists() and set(database.list_files(db, "pdf")) == {two}

    sheet = b"po_number,vendor_name,po_date,valid_until,product_code,description,quantity,unit_price\nPO-9,ABC Technologies Pvt Ltd,2026-10-01,2027-03-01,X,Thing,1,5\n"
    assert refdata.upload_stamp() is None and len(data.orders()[1]) == 36
    refdata.use_file(sheet)
    assert [o.po_number for o in data.orders()[1]] == ["PO-9"] and refdata.upload_stamp()
    refdata.use_samples()
    assert len(data.orders()[1]) == 36


def test_the_app_itself(db, app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(storage, "DEFAULT_DB", db)  # `app` points it at a file
    process_on_screen(app, "05_over_tolerance.pdf")
    for page in ("process", "review_queue", "invoices", "orders", "dashboard", "settings"):
        app.switch_page(f"app_pages/{page}.py").run()
        assert not app.exception and not app.error
    pick(app.button, "Reset history").click().run()
    pick(app.checkbox, "I understand").check().run()
    pick(app.button, "Delete all runs").click().run()
    assert not app.exception and storage.list_results(db) == []


def test_a_database_lost_while_in_use_is_explained(app, monkeypatch):  # noqa: F811
    def gone(*_):
        raise psycopg.OperationalError("server db.internal closed the connection")
    monkeypatch.setattr(inbox, "emails", gone)
    app.run()
    assert "cannot be reached" in app.error[0].value and not app.exception


def test_an_unreachable_database_is_explained(app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(storage, "DEFAULT_DB", "postgresql://user:hunter2@127.0.0.1:1/none?connect_timeout=1")
    monkeypatch.setattr(database, "WAIT", 1)
    app.run()
    assert "cannot be reached" in app.error[0].value and "hunter2" not in app.error[0].value and not app.exception

"""Screen tests. Offline: the real app runs, with extraction replaced by known sample contents."""

import re

import pytest
from streamlit.testing.v1 import AppTest

from apkit import pipeline, settings, storage
from interface import components, documents, insight, shell
from interface.text import money, plain, regroup, unnumbered
from test_stage_3 import ROOT, SAMPLES, reader

real_process = pipeline.process


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_DB", tmp_path / "app.db")
    monkeypatch.setattr(pipeline, "process", lambda name, content, extract=None, **options: real_process(
        name, content, extract=extract or reader(SAMPLES[name]), **options))
    monkeypatch.delenv("APP_PASSCODE", raising=False)
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()


def pick(widgets, label):
    return next(w for w in widgets if w.label == label)


def go(app, page):
    app.switch_page(page).run()
    assert not app.exception


def choose(app, name):
    app.file_uploader[0].set_value((name, (ROOT / "samples" / name).read_bytes(), "application/pdf")).run()


def process(app, name):
    go(app, shell.PROCESS)
    if "result" in app.session_state:  # the last result is still open
        app.button(key="back").click().run()
    choose(app, name)
    app.button(key="analyse").click().run()
    assert not app.exception
    assert app.session_state["result"]["filename"] == name


def metrics(app):
    return {m.label: m.value for m in app.metric}


def html(app):
    return "".join(element.proto.body for element in app.get("html"))


def test_every_page_opens_with_no_history(app):
    for page, title in ((shell.QUEUE, "Review Queue"), (shell.ORDERS, "Purchase Orders"), (shell.SUPPLIERS, "Suppliers"), (shell.DASHBOARD, "Dashboard"),
                        (shell.INVOICES, "Invoices"), (shell.SETTINGS, "Settings"), (shell.PROCESS, "Invoice Intake")):
        go(app, page)
        assert app.title[0].value == title


def test_analyse_needs_a_document(app):
    assert app.button(key="analyse").disabled
    choose(app, "01_clean_laptops.pdf")
    assert not app.button(key="analyse").disabled


def test_an_uploaded_pdf_is_analysed_and_kept(app):
    content = (ROOT / "samples" / "01_clean_laptops.pdf").read_bytes()
    choose(app, "01_clean_laptops.pdf")
    app.button(key="analyse").click().run()
    assert not app.exception
    result = app.session_state["result"]
    assert result["status"] == "approved"
    assert documents.find(result["file_hash"]) == content
    assert len(storage.list_results(storage.DEFAULT_DB)) == 1


def test_the_page_can_be_cleared_for_another_invoice(app):
    process(app, "01_clean_laptops.pdf")
    assert "No mailbox connected" not in html(app)  # the preview is in its place
    app.button(key="back").click().run()
    assert not app.exception and "result" not in app.session_state and app.file_uploader[0].value is None
    assert app.button(key="analyse").disabled and "No mailbox connected" in html(app) and not app.selectbox


def test_a_failure_is_not_shown_as_success(app):
    process(app, "16_corrupt.pdf")
    page = html(app)
    assert "Could not process" in page and "Approved" not in page
    assert components.tracker(app.session_state["result"]).count('class="passed"') == 0


def test_figures_categories_reopen_and_reset(app):
    for name in ("01_clean_laptops.pdf", "04_duplicate_resent.pdf", "05_over_tolerance.pdf", "16_corrupt.pdf"):
        process(app, name)
    go(app, shell.DASHBOARD)
    shown = metrics(app)
    assert shown.pop("Average time").endswith(" s")
    assert shown == {"Processed": "4", "Automation rate": "50%"}
    page = html(app)
    assert "<strong>1</strong><div><b>invoice needs a decision</b>" in page
    for label in ("Approved", "Pending review", "Rejected", "Could not process"):
        assert f"<span>{label}</span><b>1</b><small>25%</small>" in page

    go(app, shell.INVOICES)
    listed = lambda: re.findall(r'class="via" title="([^"]+)"', html(app))  # noqa: E731
    for name, files in {
            "All": ["16_corrupt.pdf", "05_over_tolerance.pdf", "04_duplicate_resent.pdf", "01_clean_laptops.pdf"],
            "Processed": ["04_duplicate_resent.pdf", "01_clean_laptops.pdf"], "Under review": ["05_over_tolerance.pdf"],
            "Approved": ["01_clean_laptops.pdf"], "Rejected": ["04_duplicate_resent.pdf"], "Duplicates": ["04_duplicate_resent.pdf"],
            "Not read": ["16_corrupt.pdf"]}.items():
        app.session_state["invoice_category"] = name
        app.run()
        assert not app.exception and listed() == files, name
    app.session_state["invoice_category"] = "All"
    app.run()
    pick(app.multiselect, "Failed check").select("Duplicate check").run()
    assert listed() == ["04_duplicate_resent.pdf"]
    pick(app.multiselect, "Failed check").unselect("Duplicate check").run()
    pick(app.text_input, "Search").input("po-1004").run()
    assert listed() == ["05_over_tolerance.pdf"]

    app.session_state["history_run"] = storage.list_results(storage.DEFAULT_DB)[-1]["run_id"]  # what View does
    app.run()
    assert not app.exception and "All checks passed" in html(app)
    pick(app.button, "Back to invoices").click().run()
    assert app.title[0].value == "Invoices"

    go(app, shell.SETTINGS)
    pick(app.button, "Reset history").click().run()
    pick(app.checkbox, "I understand").check().run()
    pick(app.button, "Delete all runs").click().run()
    assert not app.exception
    assert storage.list_results(storage.DEFAULT_DB) == []
    assert not list(documents.FOLDER.glob("*.pdf"))

    process(app, "01_clean_laptops.pdf")  # not a duplicate any more
    assert app.session_state["result"]["status"] == "approved"


def test_review_queue_filters_open_and_decide(app):
    for name in ("05_over_tolerance.pdf", "14_missing_invoice_number.pdf"):
        process(app, name)
    go(app, shell.QUEUE)
    listed = lambda: re.findall(r'class="po" title="([^"]*)"', html(app))  # noqa: E731
    assert app.session_state["queue_category"] == "All" and len(listed()) == 2
    app.session_state["queue_category"] = "Missing data"
    app.run()
    assert listed() == ["PO-1010"]
    pick(app.text_input, "Search").input("sharda").run()
    assert not listed() and "No invoices match" in html(app)
    run_id = next(r["run_id"] for r in storage.list_results(storage.DEFAULT_DB) if r["filename"].startswith("05"))
    app.session_state["queue_run"] = run_id
    app.run()
    page = html(app)
    assert app.title[0].value == "SIC-7781"
    assert "+10.0%" in page and "₹12,98,000.00" in page and "Permitted tolerance" in page
    app.radio(key=f"choice_queue_{run_id}").set_value("Reject").run()
    app.button(key=f"reject_queue_{run_id}").click().run()
    assert "name and a reason" in app.error[0].value
    pick(app.text_input, "Your name").input("Asha")
    pick(app.text_input, "Reason (required)").input("Price not agreed")
    app.button(key=f"reject_queue_{run_id}").click().run()
    assert not app.exception
    assert app.session_state["queue_category"] == "Missing data" and "<b>1</b>" not in html(app) and len(storage.list_results(storage.DEFAULT_DB)) == 2
    assert next(r for r in storage.list_results(storage.DEFAULT_DB) if r["run_id"] == run_id)["status"] == "rejected"


def test_the_audit_trail_names_who_did_each_step(app):
    process(app, "05_over_tolerance.pdf")
    go(app, shell.QUEUE)
    pick(app.button, "Start reviewing").click().run()
    assert not app.exception and app.title[0].value == "SIC-7781"
    page = html(app)
    assert "Areas of discrepancy" in page and "Next step" not in page
    assert "Waiting for a decision" in page and "Read by Claude" in page
    pick(app.text_input, "Your name").input("Asha <b>")
    pick(app.text_input, "Reason (required)").input("Agreed by phone")
    app.button(key=f"approve_queue_{storage.list_results(storage.DEFAULT_DB)[0]['run_id']}").click().run()
    assert not app.exception and not app.error
    saved = storage.list_results(storage.DEFAULT_DB)[0]
    trail = components.trail(saved)
    assert trail.count("<li><em") == 5 and "Asha &lt;b&gt;: Agreed by phone" in trail


def test_purchase_order_usage(app):
    process(app, "08_split_first_instalment.pdf")
    go(app, shell.ORDERS)
    cards = app.session_state["order_category"], html(app).count('class="regrow orders"')
    assert cards == ("All", 10)
    pick(app.text_input, "Search by PO number or supplier").input("PO-1005").run()
    page = html(app)
    assert page.count('class="regrow orders"') == 1
    assert [money for money in re.findall(r'class="sum">([^<]+)<', page) if money.startswith("₹")] == [
        "₹1,98,240", "₹99,120", "₹99,120"]
    assert "</i>50%</span>" in page
    app.button(key="po_open_PO-1005").click().run()  # what a click on the row presses
    assert not app.exception
    assert metrics(app)["Remaining balance"] == "₹99,120"
    assert list(app.dataframe[-1].value["Invoice"]) == ["BRL-0921"]


def test_passcode_hides_everything(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_DB", tmp_path / "app.db")
    monkeypatch.setenv("APP_PASSCODE", "open-sesame")
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not app.title and not app.error
    app.text_input[0].input("wrong").run()
    assert not app.title and app.error
    app.text_input[0].input("open-sesame").run()
    assert app.title


def test_document_text_is_shown_as_text():
    invoice = SAMPLES["01_clean_laptops.pdf"].model_dump()
    invoice["line_items"][0]["description"] = "<img src=x onerror=alert(1)>"
    assert "<img" not in components.line_comparison(invoice, None)
    assert "<b>" not in components.facts({"Supplier": "<b>ACME</b>"})
    assert plain("[pay](http://x)") == r"\[pay\](http\://x)"


def test_overcharge_is_marked_in_the_comparison(app):
    process(app, "05_over_tolerance.pdf")
    result = app.session_state["result"]
    assert "+10.0%" in components.line_comparison(result["invoice"], result["purchase_order"])


def test_rupees_are_grouped_as_lakh_and_crore():
    assert [money(v, "INR") for v in (0, 999.5, 100000, 1100000, 123456789)] == \
        ["₹0.00", "₹999.50", "₹1,00,000.00", "₹11,00,000.00", "₹12,34,56,789.00"]
    assert money(1100000, "INR", decimals=False) == "₹11,00,000"
    assert money(1100000, "USD") == "USD 1,100,000.00"
    assert regroup("Invoiced 1,298,000.00 against 12,500.00 (2%).", "INR") == "Invoiced 12,98,000.00 against 12,500.00 (2%)."
    assert regroup("1,298,000.00", "USD") == "1,298,000.00"


def test_the_queue_export_cannot_carry_a_formula(app, tmp_path, monkeypatch):
    import csv
    import streamlit as st
    from test_stage_3 import SAMPLES, reader
    from apkit.pipeline import process as run_one
    db, saved = tmp_path / "export.db", []
    monkeypatch.setattr(storage, "DEFAULT_DB", db)
    invoice = SAMPLES["05_over_tolerance.pdf"].model_copy(update={"invoice_number": '=HYPERLINK("x")'})
    run_one("a.pdf", (ROOT / "samples" / "05_over_tolerance.pdf").read_bytes(), extract=reader(invoice), db=db)
    real = st.delta_generator.DeltaGenerator.download_button
    monkeypatch.setattr(st.delta_generator.DeltaGenerator, "download_button", lambda self, label, data, *a, **k: saved.append(data) or real(self, label, data, *a, **k))
    app.switch_page(shell.QUEUE).run()
    assert not app.exception
    row, = csv.DictReader(saved[0].decode("utf-8-sig").splitlines())
    assert row["Invoice number"] == '\'=HYPERLINK("x")' and "Priority" not in row


def test_approval_rules_are_saved_and_used(app):
    go(app, shell.SETTINGS)
    amount = "A person decides from this total"
    assert amount not in [n.label for n in app.number_input]  # off until switched on
    pick(app.toggle, "Approval limit").set_value(True).run()
    pick(app.button, "Save rules").click().run()
    assert app.error and settings.load(storage.DEFAULT_DB).approval_limit == 0  # on, but no amount yet
    pick(app.number_input, amount).set_value(1000.0)
    pick(app.toggle, "Review every invoice that names no PO").set_value(True)
    pick(app.button, "Save rules").click().run()
    assert not app.exception and settings.load(storage.DEFAULT_DB) == settings.Rules(approval_limit=1000, require_po_number=True)
    process(app, "01_clean_laptops.pdf")
    result = app.session_state["result"]
    assert result["status"] == "pending_review" and insight.exceptions(result) == ["Above approval limit"]


def test_each_stage_is_a_dropdown_shaded_by_its_worst_check():
    def shown(*statuses):
        names = ("line_match", "amount", "po_tax")
        return components.checks([{"name": n, "status": s, "detail": "Why."} for n, s in zip(names, statuses)], "INR")
    assert '<details class="group passed"><summary>' in shown("passed", "passed")
    assert '<details class="group failed">' in shown("passed", "warning", "failed")
    assert '<details class="group warning">' in shown("passed", "not_checked")
    assert "1 of 3 passed" in shown("passed", "warning", "failed")


@pytest.mark.parametrize("stored, shown", [
    ("The same invoice is already awaiting review in RUN-2026-0007.", "The same invoice is already awaiting review."),
    ("Invoice number A-1 was seen in RUN-2026-0007 with a different total.", "Invoice number A-1 was seen earlier with a different total."),
    ("Same supplier and total as RUN-2026-0007, and", "Same supplier and total as an earlier invoice, and")])
def test_run_numbers_are_left_out_of_sentences(stored, shown):
    assert unnumbered(stored) == shown


def test_the_dashboard_counts_every_purchase_order_once(app):
    from interface import data, insight, order_register
    process(app, "01_clean_laptops.pdf")
    go(app, shell.DASHBOARD)
    _, orders = data.orders()
    shares = order_register.shares(orders, {o.po_number: insight.usage(o, data.history()) for o in orders})
    assert not app.exception and sum(shares.values()) == len(orders)
    page = html(app)
    assert all(f"<span>{name}</span><b>{n}</b>" in page for name, n in shares.items())
    next(b for b in app.button if b.label == "View purchase orders").click().run()
    assert not app.exception and app.title[0].value == "Purchase Orders"

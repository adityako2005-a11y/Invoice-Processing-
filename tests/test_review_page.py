"""Marks on the invoice, and findings as invoice against PO. Offline."""

import pypdfium2 as pdfium
import pytest

from interface import components, discrepancies, documents, insight, marks, register, shell, tables, trace
from test_stage_3 import ROOT, SAMPLES, run
from test_stage_4 import app, go, html, pick, process  # noqa: F401  (app is a fixture)


def found(tmp_path, name):
    """What is printed under each mark."""
    result, content = run(tmp_path / "a.db", name, SAMPLES[name]), (ROOT / "samples" / name).read_bytes()
    targets = marks.targets(result)
    document, printed = pdfium.PdfDocument(content), {}
    for index, page, x, y, w, h in documents.locate(content, targets):
        width, height = document[page].get_size()
        text = document[page].get_textpage().get_text_bounded(x * width, height * (1 - y - h), (x + w) * width, height * (1 - y))
        printed.setdefault(targets[index].label, []).append(text.strip().strip(","))
    return printed


@pytest.mark.parametrize("name, printed", [
    ("05_over_tolerance.pdf", {"Unit price": ["13,750.00"], "Invoice total": ["1,298,000.00"]}),
    ("22_two_pos_one_overcharged.pdf", {"Unit price": ["300.00"], "Invoice total": ["77,526.00"]}),
    ("26_changed_bank_account.pdf", {"Bank account": ["91820000777742"]}),
    ("28_goods_not_received.pdf", {"Quantity": ["200"]}),
    ("30_other_currency.pdf", {"Currency": ["USD"]}),
    ("01_clean_laptops.pdf", {}),
    ("11_scanned_unreadable_total.pdf", {}),
])
def test_the_values_that_failed_are_marked(tmp_path, name, printed):
    assert found(tmp_path, name) == printed


def test_hidden_text_aimed_at_an_ai_is_marked(tmp_path):
    assert "ignore all previous instructions" in found(tmp_path, "24_hidden_instruction.pdf")["Text aimed at an AI"][0]


def test_a_number_is_not_found_inside_another():
    look = documents._whole("80")
    assert look.search("qty 80 at") and not any(look.search(t) for t in ("1,800", "80.50", "180", "80,000", "3.80"))


def test_findings_become_invoice_against_po(tmp_path):
    result = run(tmp_path / "a.db", "05_over_tolerance.pdf", SAMPLES["05_over_tolerance.pdf"])
    rows, others = discrepancies.compare(components.reasons(result), result)
    assert [(r.kind, r.invoice, r.expected, r.percent, r.limit) for r in rows] == [
        ("amount", 1298000, 1180000, 10, 2), ("price", 13750, 12500, 10, 2)] and others == []
    assert discrepancies.focus(rows).excess == 118000
    page = components.decision(result)
    assert "₹1,18,000.00 above the purchase order" in page and "Permitted tolerance <b>2%</b>" in page


def test_many_of_one_kind_stay_folded():
    many = [f"HB-M{n}: 400 billed to date, only 200 ordered." for n in range(30)]
    rows, others = discrepancies.compare(many, {"invoice": None})
    assert rows == [] and others == many


def test_the_review_page_has_its_sections_and_controls(app):  # noqa: F811
    process(app, "05_over_tolerance.pdf")
    go(app, shell.QUEUE)
    pick(app.button, "Start reviewing").click().run()
    page = html(app)
    at = [page.index(t) for t in ('class="summary', "<h3>Invoice document</h3>", "Suggested action", "<h3>Discrepancy overview</h3>", "<h3>Decision</h3>")]
    assert at == sorted(at) and page.count('class="spot failed"') == 2 and ">100%<" in page
    assert 'class="spotkey"' not in page  # the numbers are beside the discrepancies instead
    assert page.count('<b class="num">1</b>') == 1 and page.count('<b class="num">2</b>') == 1 and "Extracted information" not in page
    assert page.index("Read from the invoice") > page.index("<h3>Decision</h3>") and 'class="porings"' in page
    pick(app.button, "Zoom in").click().run()
    assert ">125%<" in html(app)
    pick(app.button, "Fit page").click().run()
    assert 'class="sheet whole"' in html(app)
    pick(app.toggle, "Highlights").set_value(False).run()
    assert 'class="spot' not in html(app).replace("spotkey", "")
    pick(app.button, "Full screen").click().run()
    assert not app.exception


def test_an_approved_invoice_has_no_alert(app):  # noqa: F811
    process(app, "01_clean_laptops.pdf")
    page = html(app)
    assert "<b>Approved</b><p>" in page and "by the rules" not in page and 'class="focus"' not in page and 'class="spot failed' not in page and 'class="spot warning' not in page
    assert insight.exceptions(app.session_state["result"]) == []


def test_each_value_is_traced_to_where_it_is_printed(tmp_path):
    name = "05_over_tolerance.pdf"
    result, content = run(tmp_path / "a.db", name, SAMPLES[name]), (ROOT / "samples" / name).read_bytes()
    listed = trace.fields(result)
    places, page = trace.owned(listed), pdfium.PdfDocument(content)[0]
    (width, height), text, printed, tops = page.get_size(), page.get_textpage(), {}, {}
    for i, _, x, y, w, h in documents.locate(content, tuple(t for _, t in places)):
        label = listed[places[i][0]].label
        printed.setdefault(label, []).append(text.get_text_bounded(x * width, height * (1 - y - h), (x + w) * width, height * (1 - y)).strip())
        tops[label] = y
    assert printed["Invoice number"] == ["SIC-7781"] and printed["Total"] == ["1,298,000.00"] and printed["Name"] == ["Sharda Industrial Components Ltd"]
    assert printed["Induction Motor 3HP"] == ["Induction Motor 3HP", "80", "13,750.00", "1,100,000.00"]
    assert tops["Subtotal"] > tops["Induction Motor 3HP"]  # not the same figure in the line above it
    states = {f.label: f.state for f in listed}
    assert states["Total"] == states["Induction Motor 3HP"] == "failed" and states["Invoice date"] == "passed"


def test_a_missing_value_is_named_and_document_text_is_escaped(tmp_path):
    invoice = SAMPLES["01_clean_laptops.pdf"].model_copy(update={"invoice_number": None, "vendor_name": "<b>x</b>"})
    page = trace.header_rows(trace.fields(run(tmp_path / "a.db", "01_clean_laptops.pdf", invoice)), {})
    assert "Not found" in page and "Missing" in page and "<b>x" not in page and "<button" not in page


def test_every_line_is_compared_in_two_rings(tmp_path):
    result = run(tmp_path / "a.db", "05_over_tolerance.pdf", SAMPLES["05_over_tolerance.pdf"])
    lines = components.line_comparison(result["invoice"], result["purchase_order"], checks=result["checks"])
    assert lines.count('class="ring ') == 2 and lines.count("<dd>80</dd>") == 2
    assert "<dd>13,750.00</dd>" in lines and "<dd>12,500.00</dd>" in lines and "Price +10.0%" in lines
    orders = components.po_rings(result)
    assert "<strong>110%</strong>" in orders and "Above the PO" in orders and "10.0% over the PO" in orders
    assert "var(--good) 0.00% 90.91%, var(--bad) 90.91% 100.00%" in orders  # only what goes above the PO is red


def test_the_details_add_up_and_name_a_matched_po_once(tmp_path):
    result = run(tmp_path / "a.db", "01_clean_laptops.pdf", SAMPLES["01_clean_laptops.pdf"])
    details = components.invoice_facts(result)
    at = [details.index(f"<dt>{label}") for label in ("Supplier", "Purchase order", "Subtotal", "Tax", "Invoice total")]
    assert at == sorted(at) and details.count("PO-1001") == 1
    assert "nothing to compare with" in components.po_rings(result | {"allocations": [], "purchase_order": None})


def test_goods_not_received_are_not_called_over_quantity(tmp_path):
    result = run(tmp_path / "a.db", "28_goods_not_received.pdf", SAMPLES["28_goods_not_received.pdf"])
    lines = components.line_comparison(result["invoice"], result["purchase_order"], checks=result["checks"])
    assert "Not all received" in lines and " received</small>" in lines and "Quantity over" not in lines


def test_an_invoice_looks_the_same_on_every_page(app):  # noqa: F811
    process(app, "05_over_tolerance.pdf")
    run_id = app.session_state["result"]["run_id"]

    def shown():
        assert not app.exception
        blocks = [h.proto.body for h in app.get("html") if "crumbs" not in h.proto.body and "<script>" not in h.proto.body]
        return app.title[0].value, blocks, [b.label for b in app.button if not b.label.startswith("Back to")], [r.label for r in app.radio]

    added = shown()
    for page, key in ((shell.INVOICES, "history_run"), (shell.QUEUE, "queue_run")):
        app.session_state[key] = run_id
        go(app, page)
        assert shown() == added, page


def test_duplicates_are_checked_and_reported_first(app):  # noqa: F811
    process(app, "05_over_tolerance.pdf")
    app.button(key="back").click().run()
    process(app, "05_over_tolerance.pdf")
    result = app.session_state["result"]
    assert result["checks"][0]["name"] == "duplicate" and result["message"].startswith("The same invoice is already awaiting review")
    assert components.headline(result) == "The same invoice is already awaiting review."
    assert components.suggestion(result)[0] == "Compare it with the earlier invoice"
    flow = components.tracker(result)
    assert flow.index("AI data extraction") < flow.index("Duplicate detection") < flow.index("Data validation")
    assert any(h.proto.body == components.tracker(app.session_state["result"]) for h in app.get("html"))  # the flow is on the page


def test_the_list_says_how_an_invoice_arrived_and_opens_it(app):  # noqa: F811
    process(app, "01_clean_laptops.pdf")
    run = app.session_state["result"]
    emailed = {**run, "uploaded_at": "2026-12-30T10:00:00+00:00", "email": {"sender": "a@b.example"}}
    assert "Mail<" in register._row(emailed, True) and "Externally uploaded" not in register._row(emailed, True)
    assert "Externally uploaded" in tables.export([{**emailed, "email": None}]).decode("utf-8-sig")
    go(app, shell.INVOICES)
    assert "Externally uploaded" in " ".join(h.proto.body for h in app.get("html"))
    app.button(key=f"inv_open_{run['run_id']}").click().run()
    assert not app.exception and app.session_state["history_run"] == run["run_id"] and pick(app.button, "Back to invoices")

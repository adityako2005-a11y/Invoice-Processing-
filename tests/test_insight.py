"""Dashboard, queue and PO figures. Offline."""

from apkit import refdata, storage
from apkit.review import review
from interface import charts, components, insight
from test_stage_3 import SAMPLES, run


def history_of(db, *numbers):
    for number in numbers:
        name = next(n for n in SAMPLES if n.startswith(number))
        run(db, name, SAMPLES[name])
    return storage.list_results(db)


def test_exceptions(tmp_path):
    runs = {r["filename"][:2]: r for r in history_of(tmp_path / "r.db", "01", "04", "05", "06", "12", "14", "15")}
    assert {k: insight.exceptions(r) for k, r in runs.items()} == {
        "01": [], "04": ["Duplicate invoice"], "05": ["Amount discrepancy"], "06": ["PO mismatch"],
        "12": ["Vendor problem", "PO mismatch"], "14": ["Missing or unclear data"], "15": ["Not an invoice"]}


def test_efficiency_counts_a_reviewed_run_as_manual(tmp_path):
    db = tmp_path / "r.db"
    history = history_of(db, "01", "04", "05", "16")
    held = next(r["run_id"] for r in history if r["status"] == "pending_review")
    review(held, "Asha", True, "Price rise agreed", {}, db)
    history = storage.list_results(db)
    share = insight.efficiency(history)
    assert (share["automation"], share["review"], share["extraction"], share["timed"]) == (0.5, 0.25, 0.75, 3)
    assert ("Amount discrepancy", 1) in insight.exception_counts(history)  # still counted after the reviewer accepted it


def test_runs_saved_before_times_were_recorded(tmp_path):
    history = history_of(tmp_path / "r.db", "01")
    del history[0]["duration_seconds"], history[0]["billed_before"]
    assert insight.efficiency(history)["seconds"] is None


def test_usage_matches_the_approval_rules(tmp_path):
    history = history_of(tmp_path / "r.db", "02", "09")  # PO-1009: opening 566,400, then 377,600 approved, then one held
    order = next(o for o in refdata.load()[1] if o.po_number == "PO-1009")
    use = insight.usage(order, history)
    assert (use["opening"], use["approved"], use["remaining"], use["held"], use["share"]) == (566400, 377600, 0, 566400, 1)


def test_trend_keeps_quiet_days():
    runs = [{"uploaded_at": f"2026-12-{day}T10:00:00+00:00", "status": "approved"} for day in ("01", "01", "03")]
    daily = [r["Invoices"] for r in insight.trend(runs, weekly=False) if r["Outcome"] == "Approved"]
    assert daily == [2, 0, 1]
    assert [r["Invoices"] for r in insight.trend(runs, weekly=True) if r["Outcome"] == "Approved"] == [3]


def test_charts_draw_for_short_long_and_multi_year_periods():
    for dates in (["2026-12-01"], ["2026-12-01", "2026-12-20"], ["2025-01-01", "2026-12-20"]):
        rows = insight.trend([{"uploaded_at": d, "status": "approved"} for d in dates], weekly=False)
        chart = charts.trend(rows, False, 200).to_dict()
        labels = {row["Label"] for data in chart["datasets"].values() for row in data}
        assert len(labels) == len({r["Period"] for r in rows})  # no two periods share a label


def test_the_flow_accounts_for_every_run():
    def run(status, invoice=True, **more):
        return {"status": status, "invoice": {} if not invoice else {"currency": "INR"}, **more}
    runs = [run("approved"), run("rejected", email={"sender": "a"}), run("approved", review={"decision": "approved"}),
            run("pending_review"), run("processing_error", invoice=False)]
    counts = insight.flow(runs)
    assert counts == {"received": 5, "email": 1, "read": 4, "rules": 2, "person": 2, "open": 1}
    assert "1 could not be read" in components.flow(counts) and "1 still waiting" in components.flow(counts)


def test_reasons_are_separate_and_complete(tmp_path):
    runs = history_of(tmp_path / "r.db", *[name[:2] for name in SAMPLES])
    for r in runs:  # nothing lost or added, whatever the outcome
        squash = lambda text: "".join(c for c in text.lower() if c.isalnum())
        assert squash("".join(components.reasons(r))) == squash(r["message"]), r["filename"]
    held = next(r for r in runs if r["filename"].startswith("05"))
    assert len(components.reasons(held)) == 2  # the price, and the amount against the PO


def test_one_check_about_several_lines_gives_one_reason_each():
    lines = "Line 1 (Laptop; 16 GB) is not on the PO; line 2 (Monitor) is not on the PO; MTR-3HP: 160.0 billed to date, only 80 ordered."
    tax = "Tax 630,000.00; 18% as on the PO gives 626,400.00."
    result = {"message": f"{lines} {tax}", "checks": [{"detail": lines}, {"detail": tax}]}
    assert components.reasons(result) == [
        "Line 1 (Laptop; 16 GB) is not on the PO.", "Line 2 (Monitor) is not on the PO.",
        "MTR-3HP: 160.0 billed to date, only 80 ordered.", tax]


def test_findings_are_short_and_long_runs_are_folded():
    many = "; ".join(f"HB-M{n}: 400 billed to date, only 200 ordered" for n in range(30)) + "."
    page = components.bullets(components.separate(many), "INR")
    assert page.count("<summary>") == 1 and "<summary>30 items billed above the quantity ordered</summary>" in page
    assert page.count("<li>") == 31 and "<li>HB-M7: 400 billed, 200 ordered</li>" in page
    amount = "Already invoiced 131,570.00 + this invoice 131,570.00 = 263,140.00 against a PO of 131,570.00 (+100.0%, over the 2% tolerance)."
    price = "Line 1 unit price 13,750.00 is 10.0% above the PO price 12,500.00."
    assert components.bullets([price, amount], "INR") == (
        '<ul class="findings"><li>Line 1: price 13,750.00, PO price 12,500.00 (+10.0%)</li>'
        "<li>Total billed 2,63,140.00, PO amount 1,31,570.00 (+100.0%, limit 2%)</li></ul>")
    assert "&lt;b&gt;" in components.bullets(["<b>x</b>"], None)


def test_a_short_trend_is_padded_to_a_week():
    rows = insight.trend([{"uploaded_at": "2026-12-27T01:00:00+00:00", "status": "approved"}], weekly=False, least=7)
    days = sorted({r["Period"] for r in rows})
    assert (days[0], days[-1], len(days)) == ("2026-12-21", "2026-12-27", 7) and sum(r["Invoices"] for r in rows) == 1

"""The rules under Settings. Offline."""

import pytest

from apkit import settings
from apkit.review import review
from apkit.settings import Rules
from test_stage_3 import SAMPLES, failed, run


@pytest.mark.parametrize("name, rules, check", [
    ("07_no_po_one_candidate.pdf", Rules(require_po_number=True), "po_reference"),
    ("01_clean_laptops.pdf", Rules(approval_limit=5900000), "approval_limit"),
])
def test_each_company_rule_asks_for_a_person(tmp_path, name, rules, check):
    db = tmp_path / "a.db"
    assert run(tmp_path / "off.db", name, SAMPLES[name])["status"] == "approved"  # off by default
    settings.save(rules, db)
    assert settings.load(db) == rules
    result = run(db, name, SAMPLES[name])
    assert result["status"] == "pending_review" and failed(result) == {check}
    done = review(result["run_id"], "Asha", True, "Checked", db=db)
    assert done["status"] == "approved" and done["review"]["overridden_checks"] == [check]


def test_rules_that_are_met_change_nothing(tmp_path):
    db = tmp_path / "a.db"
    settings.save(Rules(require_po_number=True, approval_limit=5900000.01), db)
    assert run(db, "01_clean_laptops.pdf", SAMPLES["01_clean_laptops.pdf"])["status"] == "approved"

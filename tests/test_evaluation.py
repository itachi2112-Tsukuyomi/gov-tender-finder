import json
from pathlib import Path

from tenders.evaluation import SCORED_FIELDS, EvalReport, add_to_report, field_correct, get_path, score_document
from tenders.extraction import TenderFields

from .conftest import SAMPLE_FIELDS

ROOT = Path(__file__).resolve().parent.parent


def test_field_comparisons():
    assert field_correct("datetime", "2027-01-05T15:00", "2027-01-05T15:00:00")
    assert not field_correct("datetime", "2027-01-05T15:00", "2027-01-05T03:00")
    assert field_correct("amount", 4_800_000, 4_810_000)  # within 0.5%
    assert not field_correct("amount", 4_800_000, 480_000)  # lakh slip
    assert field_correct("amount", 0, 0.5)
    assert field_correct("exact", True, True) and not field_correct("exact", True, False)
    assert field_correct("exact", None, None)
    assert not field_correct("amount", None, 25000)  # a made-up value where the document says nothing
    assert not field_correct("amount", 25000, None)


def test_score_and_report():
    gold = json.loads((ROOT / "eval" / "labels.example.jsonl").read_text().splitlines()[0])["gold"]
    perfect = score_document(gold, SAMPLE_FIELDS)
    assert all(perfect.values()) and set(perfect) == set(SCORED_FIELDS)

    wrong = dict(SAMPLE_FIELDS, estimated_value_inr=480_000)
    partial = score_document(gold, wrong)
    assert partial["estimated_value_inr"] is False and sum(partial.values()) == len(SCORED_FIELDS) - 1

    report = EvalReport()
    add_to_report(report, perfect)
    add_to_report(report, partial)
    add_to_report(report, score_document(gold, None))  # failed extraction
    assert report.documents == 3 and report.documents_all_correct == 1
    assert report.field_accuracy == (2 * len(SCORED_FIELDS) - 1) / (3 * len(SCORED_FIELDS))
    assert report.per_field()["estimated_value_inr"] == 1 / 3


def test_example_labels_are_well_formed():
    lines = [json.loads(x) for x in (ROOT / "eval" / "labels.example.jsonl").read_text().splitlines()]
    for row in lines:
        assert (ROOT / row["document"]).exists()
        for f in SCORED_FIELDS:
            assert f.split(".")[0] in row["gold"]
            # every scored path exists in the extraction schema
            assert get_path(SAMPLE_FIELDS, f) is not None or f in ("eligibility.startup_exemption",)
    TenderFields.model_validate(SAMPLE_FIELDS)

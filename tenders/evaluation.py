"""Field-level accuracy of extraction against hand-labelled tenders.

A label line (eval/labels.jsonl):

    {"tender": "gem:GEM/2026/B/1234567", "document": "data/documents/gem/<sha>.pdf",
     "kind": "pdf", "source": "gem", "title": "...", "gold": {...}}

`gold` holds the scored fields below, with the same names and nesting as
TenderFields. null means "the document doesn't state it"; an extraction that
returns a value there is scored wrong. Lines with "gold": null are not yet
labelled and are skipped.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from tenders.extraction import parse_ist

# field path -> comparison
SCORED_FIELDS: dict[str, str] = {
    "bid_end_datetime": "datetime",
    "estimated_value_inr": "amount",
    "emd_required": "exact",
    "emd_amount_inr": "amount",
    "eligibility.min_avg_annual_turnover_inr": "amount",
    "eligibility.min_experience_years": "exact",
    "eligibility.mse_exemption": "exact",
    "eligibility.startup_exemption": "exact",
}
AMOUNT_TOLERANCE = 0.005  # 0.5%: rounding in "Rs 12.5 Lakh"-style amounts


def get_path(obj: dict | None, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(part)
    return obj


def field_correct(kind: str, gold: Any, pred: Any) -> bool:
    if gold is None or pred is None:
        return gold is None and pred is None
    if kind == "datetime":
        g, p = parse_ist(str(gold)), parse_ist(str(pred))
        return g is not None and g == p
    if kind == "amount":
        try:
            g, p = float(gold), float(pred)
        except (TypeError, ValueError):
            return False
        return abs(g - p) <= max(1.0, abs(g) * AMOUNT_TOLERANCE)
    return gold == pred


@dataclass
class EvalReport:
    documents: int = 0
    documents_all_correct: int = 0
    correct: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    total: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    errors: list[dict] = field(default_factory=list)  # documents that failed to extract

    @property
    def field_accuracy(self) -> float | None:
        t = sum(self.total.values())
        return sum(self.correct.values()) / t if t else None

    def per_field(self) -> dict[str, float]:
        return {f: self.correct[f] / self.total[f] for f in SCORED_FIELDS if self.total[f]}


def score_document(gold: dict, pred: dict | None) -> dict[str, bool]:
    """Correctness of each scored field. A failed extraction (pred None) gets every field wrong."""
    return {f: pred is not None and field_correct(kind, get_path(gold, f), get_path(pred, f)) for f, kind in SCORED_FIELDS.items()}


def add_to_report(report: EvalReport, scores: dict[str, bool]) -> None:
    report.documents += 1
    report.documents_all_correct += all(scores.values())
    for f, ok in scores.items():
        report.total[f] += 1
        report.correct[f] += ok

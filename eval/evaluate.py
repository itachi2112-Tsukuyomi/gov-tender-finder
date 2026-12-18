"""Score extraction against labelled tenders.

    python -m eval.evaluate                          # re-run extraction on each labelled document
    python -m eval.evaluate --from-db                # score the stored extractions instead (no API calls)
    python -m eval.evaluate --labels eval/labels.example.jsonl

Writes per-document predictions to eval/results/<timestamp>.json and prints
per-field and overall accuracy.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from tenders.__main__ import NO_CREDENTIALS, is_credentials_error
from tenders.config import get_settings
from tenders.evaluation import EvalReport, SCORED_FIELDS, add_to_report, score_document

HERE = Path(__file__).resolve().parent


def load_labels(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [r for r in rows if r.get("gold") is not None]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--labels", type=Path, default=HERE / "labels.jsonl")
    p.add_argument("--from-db", action="store_true", help="use the latest stored extraction for each tender")
    p.add_argument("--limit", type=int)
    args = p.parse_args()

    settings = get_settings()
    labels = load_labels(args.labels)[: args.limit]
    if not labels:
        raise SystemExit(f"No labelled rows in {args.labels} (rows with \"gold\": null are skipped).")

    predict = _db_predictor(settings) if args.from_db else _live_predictor(settings)
    report = EvalReport()
    rows = []
    for i, label in enumerate(labels, 1):
        try:
            pred = predict(label)
            error = None
        except Exception as e:  # keep going: a failed document counts as all-wrong
            if is_credentials_error(e):
                raise SystemExit(NO_CREDENTIALS) from None
            pred, error = None, f"{type(e).__name__}: {e}"
            report.errors.append({"tender": label.get("tender"), "error": error})
        scores = score_document(label["gold"], pred)
        add_to_report(report, scores)
        rows.append({"tender": label.get("tender"), "scores": scores, "pred": pred, "gold": label["gold"], "error": error})
        print(f"[{i}/{len(labels)}] {label.get('tender')}: {sum(scores.values())}/{len(scores)} fields" + (f"  ({error})" if error else ""))

    out = HERE / "results" / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    summary = {
        "labels": str(args.labels), "mode": "db" if args.from_db else "live", "model": settings.llm_model,
        "effort": settings.llm_effort, "documents": report.documents, "field_accuracy": report.field_accuracy,
        "documents_all_correct": report.documents_all_correct, "per_field": report.per_field(), "errors": report.errors,
    }
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False, default=str))

    print()
    for f in SCORED_FIELDS:
        if report.total[f]:
            print(f"  {f:<42} {report.correct[f] / report.total[f]:6.1%}  ({report.correct[f]}/{report.total[f]})")
    print(f"\nField accuracy: {report.field_accuracy:.1%} over {report.documents} labelled tenders "
          f"({report.documents_all_correct} with every field right). Details: {out}")


def _live_predictor(settings):
    import anthropic

    from tenders.extraction import Extractor
    from tenders.storage import make_store

    extractor = Extractor(anthropic.Anthropic(), settings)
    store = make_store(settings)

    def predict(label: dict) -> dict:
        ref = label["document"]
        path = Path(ref) if Path(ref).is_absolute() or ref.startswith("s3://") else (HERE.parent / ref)
        data = store.get(ref) if ref.startswith("s3://") else path.read_bytes()
        return extractor.extract(data, label.get("kind", "pdf"), label.get("source", "gem"), label.get("title")).fields.model_dump()

    return predict


def _db_predictor(settings):
    from tenders.db import find_tender, make_sessionmaker

    sessions = make_sessionmaker(settings.database_url)

    def predict(label: dict) -> dict:
        source, _, source_id = label["tender"].partition(":")
        with sessions() as s:
            tender = find_tender(s, source, source_id)
            if tender is None or tender.latest is None:
                raise LookupError("no stored extraction")
            return tender.latest.fields

    return predict


if __name__ == "__main__":
    main()

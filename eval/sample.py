"""Pick tenders to label by hand.

    python -m eval.sample --n 200 --out eval/labels.jsonl

Draws a random sample of tenders whose documents have been downloaded, in
proportion to each source (or --gem-share), and writes one line per tender with
"gold": null. Open each document, fill in "gold" (see eval/labels.example.jsonl
and LABELLING.md), then run `python -m eval.evaluate`.

Label from the document itself, not from the model's output, so the labels
don't inherit its mistakes.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from sqlalchemy import select

from tenders.config import get_settings
from tenders.db import Tender, make_sessionmaker

EMPTY_GOLD_TEMPLATE = {
    "bid_end_datetime": None, "estimated_value_inr": None, "emd_required": None, "emd_amount_inr": None,
    "eligibility": {"min_avg_annual_turnover_inr": None, "min_experience_years": None,
                    "mse_exemption": None, "startup_exemption": None},
}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--n", type=int, default=200)
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "labels.jsonl")
    p.add_argument("--gem-share", type=float, help="fraction of the sample from GeM (default: as in the database)")
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args()
    if args.out.exists():
        raise SystemExit(f"{args.out} exists; move it away first so labels aren't overwritten.")

    rng = random.Random(args.seed)
    with make_sessionmaker(get_settings().database_url)() as s:
        pool = list(s.scalars(select(Tender).where(Tender.document_ref.is_not(None)).order_by(Tender.id)))
    by_source = {src: [t for t in pool if t.source == src] for src in ("gem", "cppp")}
    share = args.gem_share if args.gem_share is not None else (len(by_source["gem"]) / len(pool) if pool else 1.0)
    n_gem = min(len(by_source["gem"]), round(args.n * share))
    n_cppp = min(len(by_source["cppp"]), args.n - n_gem)
    picked = rng.sample(by_source["gem"], n_gem) + rng.sample(by_source["cppp"], n_cppp)

    with args.out.open("w") as f:
        for t in picked:
            f.write(json.dumps({"tender": t.key, "document": t.document_ref, "kind": t.document_kind, "source": t.source,
                                "title": t.title, "gold": None, "gold_template": EMPTY_GOLD_TEMPLATE},
                               ensure_ascii=False) + "\n")
    print(f"Wrote {len(picked)} tenders ({n_gem} GeM, {n_cppp} CPPP) to {args.out}. Fill in \"gold\" for each.")


if __name__ == "__main__":
    main()

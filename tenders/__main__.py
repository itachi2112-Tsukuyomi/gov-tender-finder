"""Command line.

    python -m tenders init-db
    python -m tenders scrape gem [--limit-docs 50]      # one run without Celery
    python -m tenders extract [--all-pending | --id 12]
    python -m tenders extract-file bid.pdf               # try extraction on any file
    python -m tenders search solar --max-value 5e6 --turnover 8e6 --experience 2 --mse
    python -m tenders stats
"""

from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select

from tenders.config import get_settings


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser(prog="tenders", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db")
    s = sub.add_parser("scrape")
    s.add_argument("source", choices=["gem", "cppp"])
    s.add_argument("--max-pages", type=int)
    s.add_argument("--limit-docs", type=int, help="download at most this many new documents")
    e = sub.add_parser("extract")
    g = e.add_mutually_exclusive_group(required=True)
    g.add_argument("--id", type=int)
    g.add_argument("--all-pending", action="store_true")
    e.add_argument("--limit", type=int)
    ef = sub.add_parser("extract-file")
    ef.add_argument("path", type=Path)
    ef.add_argument("--kind", choices=["pdf", "text"])
    ef.add_argument("--source", default="gem", choices=["gem", "cppp"])
    q = sub.add_parser("search")
    q.add_argument("keyword", nargs="?")
    q.add_argument("--source", choices=["gem", "cppp"])
    q.add_argument("--min-value", type=float)
    q.add_argument("--max-value", type=float)
    q.add_argument("--turnover", type=float, help="your average annual turnover in rupees")
    q.add_argument("--experience", type=int, help="your years of experience")
    q.add_argument("--mse", action="store_true", help="you are a registered MSE")
    q.add_argument("--startup", action="store_true", help="you are a recognised startup")
    q.add_argument("--include-closed", action="store_true")
    q.add_argument("--limit", type=int, default=50)
    sub.add_parser("stats")
    args = p.parse_args(argv)
    try:
        run(args, get_settings())
    except Exception as e:
        if is_credentials_error(e):
            raise SystemExit(NO_CREDENTIALS) from None
        raise


NO_CREDENTIALS = "No Claude credentials: run `ant auth login`, or set ANTHROPIC_API_KEY."


def is_credentials_error(e: Exception) -> bool:
    import anthropic

    return isinstance(e, anthropic.AuthenticationError) or (
        isinstance(e, TypeError) and "Could not resolve authentication method" in str(e)
    )


def run(args: argparse.Namespace, settings) -> None:

    if args.cmd == "extract-file":
        import anthropic

        from tenders.extraction import Extractor

        kind = args.kind or ("pdf" if args.path.suffix.lower() == ".pdf" else "text")
        result = Extractor(anthropic.Anthropic(), settings).extract(args.path.read_bytes(), kind, args.source, args.path.stem)
        print(json.dumps(result.fields.model_dump(), indent=2, ensure_ascii=False))
        print(f"# {result.model}, input {result.input_kind}, {result.input_tokens} in / {result.output_tokens} out tokens")
        return

    from tenders.db import Extraction, Tender, init_db, make_sessionmaker

    if args.cmd == "init-db":
        init_db(settings.database_url)
        print("Tables created.")
        return

    sessions = make_sessionmaker(settings.database_url)

    if args.cmd == "scrape":
        from tenders.pipeline import scrape_source
        from tenders.storage import make_store

        if args.max_pages:
            settings = settings.model_copy(update={"gem_max_pages": args.max_pages, "cppp_max_pages": args.max_pages})
        stats = scrape_source(args.source, settings, sessions, make_store(settings), fetch_limit=args.limit_docs)
        print(f"{stats.listed} listed, {stats.new} new, {len(stats.fetched_ids)} documents fetched, {stats.fetch_failed} failed")

    elif args.cmd == "extract":
        import anthropic

        from tenders.extraction import Extractor
        from tenders.pipeline import extract_tender
        from tenders.remote import LambdaDocumentExtractor, LocalDocumentExtractor
        from tenders.storage import make_store

        if settings.extractor == "lambda":
            worker = LambdaDocumentExtractor(settings.lambda_function_name, settings.aws_region)
        else:
            worker = LocalDocumentExtractor(make_store(settings), Extractor(anthropic.Anthropic(), settings))
        if args.id:
            ids = [args.id]
        else:
            with sessions() as s:
                q = select(Tender.id).where(Tender.status == "fetched").order_by(Tender.id)
                ids = list(s.scalars(q.limit(args.limit) if args.limit else q))
        ok = sum(extract_tender(i, sessions, worker) is not None for i in ids)
        print(f"Extracted {ok} of {len(ids)}.")

    elif args.cmd == "search":
        from tenders.search import Filters, fmt_inr, search

        f = Filters(
            keyword=args.keyword, source=args.source, min_value=args.min_value, max_value=args.max_value,
            my_turnover=args.turnover, my_experience=args.experience, mse=args.mse, startup=args.startup,
            closing_after=None if args.include_closed else datetime.now(timezone.utc), limit=args.limit,
        )
        with sessions() as s:
            rows = search(s, f)
            for t, x in rows:
                deadline = x.bid_end_at or t.closing_at
                print(f"{t.key:<28} {deadline:%d %b %H:%M} {fmt_inr(x.estimated_value_inr):>12}  "
                      f"turnover {fmt_inr(x.min_turnover_inr):>10}  exp {x.min_experience_years or '-'}y  "
                      f"MSE-exempt {'yes' if x.mse_exemption else 'no'}  {t.title[:60]}")
        print(f"{len(rows)} tenders")

    elif args.cmd == "stats":
        with sessions() as s:
            statuses = dict(s.execute(select(Tender.status, func.count()).group_by(Tender.status)).all())
            # First extraction of each tender, so re-runs are not double counted.
            rows = s.execute(select(Tender.source, func.min(Extraction.created_at))
                             .join(Extraction, Extraction.tender_id == Tender.id)
                             .group_by(Tender.id, Tender.source)).all()
            weeks: Counter = Counter()
            for source, created in rows:
                y, w, _ = created.isocalendar()
                weeks[(y, w, source)] += 1
        print("Tenders by status:", ", ".join(f"{k} {v}" for k, v in sorted(statuses.items())) or "none")
        print("Documents extracted per ISO week:")
        for (y, w) in sorted({(y, w) for y, w, _ in weeks}):
            per = {src: weeks[(y, w, src)] for src in ("gem", "cppp")}
            print(f"  {y}-W{w:02d}  GeM PDFs {per['gem']:>5}   CPPP notices {per['cppp']:>5}")


if __name__ == "__main__":
    main()

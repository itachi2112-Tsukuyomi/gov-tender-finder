# Government Tender Finder

Scrapes Indian government tenders from **GeM** (Government e-Marketplace) and **CPPP** (Central Public Procurement Portal) every day, and pulls **eligibility, deadline and value** out of each tender document with structured LLM extraction, so a bidder can search for tenders they actually qualify for.

**Tech stack:** Python, Playwright, Claude API, PostgreSQL, Celery, Redis, AWS Lambda

> **Status: prototype.** The figures under *Target results* are the goals this prototype is built to measure. They have not been measured on this code yet; the commands to measure them are in this README.

- Playwright scrapers for the GeM *All Bids* list (bid cards, pagination, bid-document PDF download) and the CPPP *Latest Active Tenders* table (each tender's full-view page).
- Celery beat runs both scrapers daily (IST). New tenders go into PostgreSQL, their documents are stored by content hash (local folder or S3), and one extraction task per document is queued.
- Extraction sends the document's text to Claude with a fixed JSON schema (structured outputs), so every response parses. It covers deadline, opening time, estimated value, EMD, ePBG, minimum turnover, years of experience, MSE and startup exemptions, OEM authorisation and required documents. Fields a document doesn't state come back as `null` instead of a guess. Scanned PDFs with no text layer go to Claude as a PDF instead.
- Extraction runs either in the Celery worker or in an **AWS Lambda** function (`EXTRACTOR=lambda`) that reads the document from S3.
- An eval scores per-field accuracy against hand-labelled tenders.

## Target results

| Metric | Target |
|---|---|
| Volume | 1,200+ tender PDFs extracted per week from GeM and CPPP |
| Extraction accuracy (eligibility, deadline, value) | 94% on 200 labelled tenders |

> Targets, not measured results: the scrapers have not run against the live portals and the 200-tender label set has not been built yet. `python -m tenders stats` and `python -m eval.evaluate` measure both (see [Measuring](#measuring)); replace the table with those numbers.

## How it works

```
Celery beat (06:10 / 06:40 IST)
   │
   ▼
scrape(gem | cppp)  ── Playwright (headless Chromium)
   │   list pages → tenders table (upsert on source + bid/tender id)
   │   new tenders → download GeM bid PDF / CPPP notice text → storage (local or S3)
   ▼
extract(tender_id)  ×N        ── Celery worker, or AWS Lambda
   │   PDF → text (pdfplumber; pypdf fallback)
   │   text → Claude, output constrained to the TenderFields JSON schema
   ▼
extractions table   ── full JSON + typed columns (deadline, value, turnover, experience, exemptions)
   ▼
python -m tenders search …   (filter by your turnover, experience, MSE/startup status, value, keyword)
```

| Portal | List page | What is extracted from |
|---|---|---|
| GeM | `bidplus.gem.gov.in/all-bids`: one card per bid with the bid number, items, quantity, ministry/department and start/end dates | The bid document PDF (`/showbidDocument/<id>`) |
| CPPP | `eprocure.gov.in/cppp/latestactivetendersnew/cpppdata`: a table of published, closing and opening dates, title, reference no., tender ID and organisation | The tender's full-view page (value, EMD, dates, work description, pre-qualification). The full document sets sit on each organisation's NIC e-procurement site behind a captcha, so they are not downloaded. |

The GeM parser goes by the visible labels ("Start Date", "End Date", "Department Name And Address") and the document links rather than CSS classes. Re-runs are idempotent: a tender seen again only has its listing refreshed, for example when a corrigendum moves the closing date.

### Extraction details

- **Schema:** `TenderFields` in `tenders/extraction.py`. Amounts are normalised to rupees (lakh and crore converted), and dates to IST `YYYY-MM-DDTHH:MM`.
- **Model:** `claude-opus-5-5` at `LLM_EFFORT=medium`. Long documents are cut at `MAX_DOCUMENT_CHARS` (150k characters by default); GeM puts the bid terms on the first pages.
- **Scanned PDFs:** under 200 characters of text per page, the PDF itself is sent (up to `MAX_PDF_PAGES`), and Claude reads the page images.
- **Failure handling:** a refusal or truncated output marks the tender `failed` with the reason, and nothing half-parsed is stored. Rate limits and connection errors are retried by Celery.
- **Refusal fallbacks are on** (`LLM_FALLBACKS=default`): if a safety classifier declines a request, the API retries it on a fallback model. Set `LLM_FALLBACKS=off` to send plain requests.

## Project layout

```
tenders/
  scrapers/gem.py, cppp.py   Playwright scrapers + HTML parsers
  pipeline.py                upsert listings, download documents, run extraction
  extraction.py              TenderFields schema and the Claude call
  pdf_text.py                PDF → text, scanned-PDF detection
  tasks.py                   Celery app and daily beat schedule
  lambda_handler.py          AWS Lambda entry point (S3 document → fields)
  remote.py                  local vs Lambda extraction
  db.py                      PostgreSQL schema (SQLAlchemy)
  search.py                  "which open tenders can I bid on?"
  evaluation.py              per-field scoring
  __main__.py                command line
eval/
  sample.py, evaluate.py     pick tenders to label; score extraction
  LABELLING.md               how to label
  labels.example.jsonl       label format (two made-up tenders)
lambda/Dockerfile            container image for the Lambda function
tests/                       parsers, pipeline, Playwright flow, Lambda, Celery, eval
```

## Running it

### 1. Install and test

```bash
python -m venv .venv && source .venv/bin/activate
```

```bash
pip install -e ".[dev]"
```

```bash
playwright install --with-deps chromium
```

```bash
docker compose up -d postgres redis
```

```bash
pytest -q
```

The tests start headless Chromium against local stand-in pages laid out like the GeM and CPPP lists (see `tests/fixtures/README.md`). Claude is faked in tests.

### 2. Try extraction on one document

Claude credentials: `ant auth login` (or set `ANTHROPIC_API_KEY`).

```bash
python -m tenders extract-file tests/fixtures/sample_gem_bid.pdf
```

### 3. One scrape by hand

```bash
cp .env.example .env
```

```bash
python -m tenders init-db
```

```bash
python -m tenders scrape gem --max-pages 2 --limit-docs 10
```

```bash
python -m tenders extract --all-pending
```

```bash
python -m tenders search laptop --turnover 50e5 --experience 2 --mse
```

### 4. Daily, with Celery

```bash
celery -A tenders.tasks worker --loglevel=info --concurrency=4
```

```bash
celery -A tenders.tasks beat --loglevel=info
```

Or `docker compose up --build`, which runs Postgres, Redis, a worker and beat.

### 5. Extraction on AWS Lambda (optional)

1. Create an S3 bucket and set `DOCUMENTS_BUCKET` so downloaded documents go to S3.
2. Build and push the image: `docker build -f lambda/Dockerfile -t tender-extractor .`, then push it to ECR and create a function from it (2 GB memory and a 120 s timeout is a reasonable start).
3. Give the function `s3:GetObject` on the bucket, and `ANTHROPIC_API_KEY` from Secrets Manager or an encrypted environment variable.
4. Give the Celery worker `lambda:InvokeFunction`, and set `EXTRACTOR=lambda`.

## Measuring

**Documents per week:**

```bash
python -m tenders stats
```

This prints tenders by status and the number of documents extracted per ISO week, for GeM and CPPP.

**Accuracy:** label a sample by hand (see `eval/LABELLING.md`), then score it:

```bash
python -m eval.sample --n 200
```

```bash
python -m eval.evaluate
```

The eval scores eight fields per tender: deadline, estimated value, EMD required, EMD amount, minimum turnover, years of experience, MSE exemption and startup exemption. Amounts count as correct within 0.5% and deadlines to the minute. A value extracted where the document states nothing counts as wrong. The output is per-field accuracy, overall field accuracy and the number of tenders with every field right.

## Notes and limits

- The scrapers were developed against local stand-in pages, not the live portals. Check them against the live sites before relying on them, because portal layouts change.
- GeM and CPPP are public portals. Keep `REQUEST_DELAY_S` at a polite value, scrape once a day, and follow each portal's terms of use.
- Documents in Hindi only are passed through as text. Check pdfplumber's Devanagari output on a few of them before trusting those extractions; switching them to PDF mode is an option.

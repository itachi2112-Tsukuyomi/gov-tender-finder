# Celery worker / beat image with Playwright's Chromium.
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY tenders ./tenders
COPY eval ./eval
RUN pip install --no-cache-dir . && playwright install --with-deps chromium
CMD ["celery", "-A", "tenders.tasks", "worker", "--loglevel=info", "--concurrency=4"]

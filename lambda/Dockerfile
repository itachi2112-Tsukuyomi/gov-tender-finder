# Extraction function: S3 document -> Claude structured extraction -> JSON.
# Build from the repository root:
#   docker build -f lambda/Dockerfile -t tender-extractor .
FROM public.ecr.aws/lambda/python:3.12
COPY lambda/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt --target "${LAMBDA_TASK_ROOT}"
COPY tenders/__init__.py tenders/config.py tenders/extraction.py tenders/pdf_text.py \
     tenders/remote.py tenders/storage.py tenders/lambda_handler.py ${LAMBDA_TASK_ROOT}/tenders/
CMD ["tenders.lambda_handler.handler"]

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 PIP_NO_CACHE_DIR=1
# OCR (Tesseract + English, Hindi, Marathi; ~100 MB) reads scanned form PDFs and forms drawn without a text layer
# (e.g. the Census household schedule). On by default; a smaller image without it:
#   docker compose build --build-arg WITH_OCR=false backend      (or WITH_OCR=false in .env)
ARG WITH_OCR=true
RUN if [ "$WITH_OCR" = "true" ]; then apt-get update \
      && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin tesseract-ocr-mar \
      && rm -rf /var/lib/apt/lists/*; fi
ENV TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
# Read the questionnaire + answer coordinates from the bundled official PDF (forms/official) -> forms/active
RUN python -m app.pdfform ingest
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=6 CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/api/health')"
# HOST: listen address, default 0.0.0.0 = IPv4 (as before). HOST=:: listens on IPv6 ONLY (uvicorn turns dual-stack
# off), so set it only on an IPv6-only private network (older Railway environments) together with BACKEND_IPV6=on on
# the frontend. New Railway environments work with the default. The port stays 8000 (on Railway set the service variable PORT=8000 so the
# health check uses it; PORT is NOT read here because docker compose passes .env, where PORT is the host port).
CMD ["sh", "-c", "exec uvicorn app.main:app --host \"${HOST:-0.0.0.0}\" --port 8000"]

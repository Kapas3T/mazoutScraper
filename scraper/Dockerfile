# Official Playwright image: Python + Chromium + all system libraries it needs.
# Keep the tag in step with the playwright version in requirements.txt.
# Build context is the repository root (see docker-compose.yml).
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble

ENV PYTHONUNBUFFERED=1 \
    PIP_BREAK_SYSTEM_PACKAGES=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY scraper/requirements.txt .
RUN pip install -r requirements.txt
COPY data/ch_postal_codes.csv data/
COPY scraper/ .
COPY shared/runwindow.py .

CMD ["python", "scraper.py"]

# Official Playwright image: Python + Chromium + all system libraries it needs.
# Keep the tag in step with the playwright version in requirements.txt.
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble

ENV PYTHONUNBUFFERED=1 \
    PIP_BREAK_SYSTEM_PACKAGES=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY scraper.py .

CMD ["python", "scraper.py"]

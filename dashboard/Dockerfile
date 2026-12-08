# Build context is the repository root (see docker-compose.yml).

# Stage 1: note which version and commit are being built, for the page footer.
# Works without .git too (e.g. files copied by hand): the footer then shows only VERSION.
FROM alpine:3.20 AS buildinfo
RUN apk add --no-cache git
COPY . /src
RUN cd /src \
 && (head -n 1 VERSION 2>/dev/null || echo) > /build-info.txt \
 && if [ -d .git ]; then \
      git config --global --add safe.directory /src; \
      git log -1 --format='%h%n%s%n%cI' >> /build-info.txt 2>/dev/null || true; \
      git remote get-url origin >> /build-info.txt 2>/dev/null || true; \
    fi

# Stage 2: the dashboard itself.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY dashboard/requirements.txt .
RUN pip install -r requirements.txt
COPY data/ch_postal_codes.csv data/
COPY dashboard/ .
COPY shared/runwindow.py shared/alertdb.py ./
COPY --from=buildinfo /build-info.txt build-info.txt

EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "app:app"]

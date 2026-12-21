# One image, three roles. Pick one with the command:
#   API       uvicorn app.main:app --host 0.0.0.0 --port 8000   (the default)
#   worker    python -m app.worker
#   migrate   python -m app.migrate                              (run once per deploy, before the others)
FROM python:3.13-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.lock .
RUN pip install -r requirements.lock
COPY alembic.ini .
COPY migrations migrations
COPY mocks mocks
COPY app app
RUN useradd --system --no-create-home app
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]

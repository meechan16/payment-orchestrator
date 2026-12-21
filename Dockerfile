# One image, three roles. Pick one with the command:
#   API       python -m app.serve        (the default; listens on $PORT, 8000 if unset)
#   worker    python -m app.worker
#   migrate   python -m app.migrate      (run once per deploy, before the others)
# The free live demo runs everything in the API process instead; see render.yaml.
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
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8000\")}/livez', timeout=2)" || exit 1
CMD ["python", "-m", "app.serve"]

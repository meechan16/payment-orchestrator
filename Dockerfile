FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md /app/
COPY concord_orchestrator /app/concord_orchestrator

RUN pip install --no-cache-dir .

EXPOSE 8000

CMD ["uvicorn", "concord_orchestrator.main:app", "--host", "0.0.0.0", "--port", "8000"]

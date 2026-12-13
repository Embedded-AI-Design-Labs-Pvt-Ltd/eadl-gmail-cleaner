FROM python:3.12-slim

RUN useradd --create-home --uid 10001 eadl
WORKDIR /app

COPY requirements-api.txt /app/requirements-api.txt
RUN pip install --no-cache-dir -r /app/requirements-api.txt

COPY src /app/src
COPY backend /app/backend

ENV PYTHONPATH=/app/src:/app/backend
USER eadl
EXPOSE 8080

CMD ["uvicorn", "eadl_backend.main:app", "--factory", "--host", "0.0.0.0", "--port", "8080"]

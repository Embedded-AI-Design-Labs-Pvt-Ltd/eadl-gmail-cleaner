FROM python:3.12-slim

WORKDIR /app
COPY src /app/src
COPY backend /app/backend
COPY requirements.txt /app/requirements.txt

ENV PYTHONPATH=/app/src:/app/backend
RUN pip install --no-cache-dir fastapi uvicorn sqlalchemy pydantic httpx

EXPOSE 8080
CMD ["uvicorn", "eadl_backend.main:app", "--host", "0.0.0.0", "--port", "8080"]

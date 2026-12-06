FROM python:3.12-slim

# Don't write .pyc files; print logs straight away
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first so Docker can reuse this layer when only code changes
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run as a normal user, not root (safer)
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser

EXPOSE 8080

# gunicorn is a production web server (Flask's built-in one is for development only)
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "--timeout", "90", "app:app"]
